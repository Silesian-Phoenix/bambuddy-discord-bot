"""Slash schemas, explicit device selection and multi-printer isolation."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch
import discord
from discord.ext import commands
import config
import approval_registry as ar
import job_registry as jr
from printers import select, PrinterSelectionError, PrinterDirectory, job_printer
from slash_setup import pin_legacy_printers, sync_commands
from cogs.monitor import MonitorCog
from cogs.submission import SubmissionCog
from test_bot import PipelineTests, request

CATALOG = [dict(id=4,name="Bambi",model="P1S"),dict(id=2,name="HiHania",model="H2S"),
    dict(id=3,name="Leosia",model="X1C"),dict(id=1,name="Wersow",model="A1")]


class SelectionTests(unittest.TestCase):
    def test_name_case_insensitive(self):
        self.assertEqual(select(CATALOG," bAMbi ")["id"],4)

    def test_model_exact_unique(self):
        self.assertEqual(select(CATALOG,"H2S")["id"],2)

    def test_duplicate_models_refused(self):
        with self.assertRaises(PrinterSelectionError):
            select(CATALOG+[dict(id=5,name="Second",model="P1S")],"P1S")

    def test_no_default_for_unknown_empty_or_partial(self):
        for query in ("",None,"Bam","unknown","99"):
            with self.subTest(query=query),self.assertRaises(PrinterSelectionError): select(CATALOG,query)

    def test_id_is_stable_on_rename(self):
        self.assertEqual(select(CATALOG,"4")["name"],"Bambi")


class RoutingTests(PipelineTests):
    # Reuse isolated temporary registries and complete regression fixture.
    def selected(self):
        r=ar.get(123);r["printer_id"]="4";ar.put(123,r)
        self.client.get_printers.return_value=CATALOG
        self.client.add_to_queue.return_value.update(printer_id=4)

    async def test_selected_printer_used_for_ams_and_queue_and_history(self):
        self.selected()
        self.assertEqual(await self.run_job(),"queued")
        self.client.get_ams_filaments.assert_awaited_once_with("4")
        self.assertEqual(self.client.add_to_queue.await_args.args[0],"4")
        self.assertEqual(jr.get(123)["printer_name"],"Bambi")
        self.assertEqual(jr.get(123)["printer_model"],"P1S")
        self.assertEqual(jr.get(123)["printer_id"],"4")

    async def test_deleted_selected_printer_never_falls_back(self):
        r=ar.get(123);r["printer_id"]="99";ar.put(123,r)
        self.assertEqual(await self.run_job(),"retry")
        self.client.get_ams_filaments.assert_not_awaited()
        self.client.add_to_queue.assert_not_awaited()

    async def test_missing_petg_message_names_device(self):
        self.client.get_file_filaments.return_value=[dict(index=0,type="PETG",color="FFFFFF")]
        await self.run_job()
        self.assertIn("PETG",ar.get(123)["detail"])
        self.assertIn("Wersow",ar.get(123)["detail"])

    async def test_lost_response_reconciles_only_selected_device(self):
        self.selected();self.client.add_to_queue.side_effect=TimeoutError()
        await self.run_job()
        self.client.get_queue.return_value=[dict(id=55,printer_id=1,library_file_id=7,status="pending")]
        self.assertEqual(await self.run_job(),"uncertain")
        self.client.add_to_queue.assert_awaited_once()
        self.client.get_queue.assert_awaited_with("4",status=None)

    async def test_legacy_requests_pinned_without_retargeting(self):
        with patch.object(config,"PRINTER_ID","1"):
            pin_legacy_printers(ar,jr,CATALOG)
        self.assertEqual(ar.get(123)["printer_name"],"Wersow")
        with patch.object(config,"PRINTER_ID","4"):
            pin_legacy_printers(ar,jr,CATALOG)
        self.assertEqual(ar.get(123)["printer_id"],"1")

    async def test_legacy_ownership_cannot_cross_printers(self):
        jr.put("7",dict(file_id="7",printer_id="1",user_id=30,notified_finish=False))
        self.assertIsNone(jr.get_for_queue_item(dict(id=9,library_file_id=7,printer_id=4)))

    async def test_cancel_selection_pins_id_in_confirmation(self):
        from cogs.commands import CommandsCog
        api=NS(get_queue=AsyncMock(return_value=[dict(id=9,library_file_id=7,printer_id=4,status="pending")]))
        cog=CommandsCog(NS(bambuddy=api,printers=NS(resolve=AsyncMock(return_value=CATALOG[0]))))
        ctx=NS(interaction=None,author=NS(id=31,roles=[NS(id=5)],bot=False),guild=NS(id=20),send=AsyncMock())
        with patch.multiple(config,APPROVER_ROLE_IDS=[5],SUPERUSER_IDS=set()):
            await CommandsCog.cancel_print.callback(cog,ctx,"Bambi",1)
        view=ctx.send.await_args.kwargs["view"]
        self.assertEqual(view.printer_id,"4")
        self.assertEqual(view.item_id,"9")
        api.get_queue.assert_awaited_once_with("4")

    async def test_monitor_uses_separate_device_telemetry(self):
        for mid,pid in ((123,"1"),(124,"4")):
            jr.put(mid,dict(request(mid),queue_id=str(mid),printer_id=pid,notified_finish=False))
        api=NS(get_printer_status=AsyncMock(side_effect=lambda pid:dict(state="PAUSE" if pid=="1" else "RUNNING",connected=True)),
            get_queue=AsyncMock(return_value=[]),get_queue_item=AsyncMock(side_effect=lambda qid:dict(id=qid,printer_id="1" if qid=="123" else "4",status="printing")))
        monitor=MonitorCog.__new__(MonitorCog)
        monitor.bot=NS(get_cog=Mock(return_value=None),bambuddy=api)
        monitor.publish=AsyncMock()
        await monitor.poll_once()
        states={call.args[0]:call.args[1]["state"] for call in monitor.publish.await_args_list}
        self.assertEqual(states,{"123":"paused","124":"printing"})

    async def test_slash_submission_stores_attachment_on_public_card(self):
        channel=Mock(spec=discord.Thread)
        channel.id=10;channel.parent_id=90;channel.guild=NS(id=20,filesize_limit=1000000);channel.name="test"
        msg=NS(id=555,attachments=[NS(id=556,url="https://invalid.example/persisted")],jump_url="https://discord.com/channels/20/10/555")
        channel.send=AsyncMock(return_value=msg)
        author=NS(id=30,roles=[],display_name="Jakub Gurgul",name="vers1211")
        ctx=NS(interaction=NS(id=500),channel=channel,author=author,guild=channel.guild,
            defer=AsyncMock(),send=AsyncMock())
        a=NS(id=3,url="https://invalid.example/source",filename="P1S_test_PLA.gcode.3mf",size=10)
        approvals=NS(refresh=AsyncMock(),decide=AsyncMock())
        bot=NS(printers=NS(resolve=AsyncMock(return_value=CATALOG[0])),get_cog=Mock(return_value=approvals))
        async def download(url,path):
            from test_filename_policy import write_3mf
            write_3mf(path,["PLA"])
        with patch.multiple(config,FORUM_CHANNEL_ID=90,ALLOWED_ROLE_IDS=set(),APPROVER_ROLE_IDS=[5],SUPERUSER_IDS=set()),patch.dict(SubmissionCog.print_cmd.callback.__globals__,download_url=download):
            await SubmissionCog.print_cmd.callback(SubmissionCog(bot),ctx,"Bambi",a)
        r=ar.get(555)
        self.assertEqual(r["folder_name"], "Discord")
        self.assertEqual((r["printer_id"],r["source_message_id"],r["attachment_id"]),("4",555,556))
        approvals.decide.assert_not_awaited()
        self.assertIn("file",channel.send.await_args.kwargs)
        self.assertEqual(r["library_filename"],"P1S_Test_PLA_JakubGurgul.gcode.3mf")
        self.assertEqual(r["original_filename"],"P1S_test_PLA.gcode.3mf")


class SlashTests(unittest.IsolatedAsyncioTestCase):
    async def test_prefix_print_consumes_attachment_and_printer(self):
        from discord.ext.commands.view import StringView
        bot=commands.Bot(command_prefix="!",intents=discord.Intents.none())
        async with bot:
            await bot.load_extension("cogs.submission")
            command=bot.get_command("print")
            attachment=Mock(spec=discord.Attachment)
            message=Mock(attachments=[attachment])
            ctx=commands.Context(message=message,bot=bot,view=StringView('"Bambi"'),prefix="!",command=command)
            await command._parse_arguments(ctx)
            self.assertEqual(ctx.args[-2:], ["Bambi",attachment])
    async def test_schema_requires_printer_and_file_and_offers_autocomplete(self):
        bot=commands.Bot(command_prefix="!",intents=discord.Intents.none())
        bot.bambuddy=None;bot.printers=None
        async with bot:
            for ext in ("cogs.submission","cogs.approvals","cogs.commands","cogs.monitor"):
                await bot.load_extension(ext)
            names={c.name for c in bot.tree.get_commands()}
            self.assertEqual(names,{"drukuj","kolejka","status","drukarki","anuluj","plyta","pingbuddy"})
            schema=bot.tree.get_command("drukuj").to_dict(bot.tree)
            options={o["name"]:o for o in schema["options"]}
            self.assertTrue(options["drukarka"]["required"])
            self.assertTrue(options["drukarka"]["autocomplete"])
            self.assertTrue(options["plik"]["required"])
            self.assertEqual(options["plik"]["type"],11)
            self.assertIs(bot.get_command("print"),bot.get_command("drukuj"))

    async def test_autocomplete_shows_real_names_and_ids(self):
        directory=PrinterDirectory(NS(get_printers=AsyncMock(return_value=CATALOG)))
        choices=await directory.choices("p1s")
        self.assertEqual([(c.name,c.value) for c in choices],[("Bambi (P1S)","4")])

    async def test_sync_confined_to_forum_guild(self):
        forum=Mock(spec=discord.ForumChannel);forum.guild=NS(id=20)
        commands_=[NS(name="drukuj")]
        tree=NS(copy_global_to=Mock(),sync=AsyncMock(return_value=commands_),get_commands=Mock(return_value=commands_))
        bot=NS(get_channel=Mock(return_value=forum),tree=tree)
        self.assertEqual(await sync_commands(bot),1)
        self.assertEqual(tree.sync.await_args.kwargs["guild"].id,20)

    async def test_sync_accepts_existing_text_channel_threads(self):
        channel=Mock(spec=discord.TextChannel);channel.guild=NS(id=20)
        commands_=[NS(name="drukuj")]
        tree=NS(copy_global_to=Mock(),sync=AsyncMock(return_value=commands_),get_commands=Mock(return_value=commands_))
        bot=NS(get_channel=Mock(return_value=channel),tree=tree)
        self.assertEqual(await sync_commands(bot),1)
        self.assertEqual(tree.sync.await_args.kwargs["guild"].id,20)

    async def test_sync_fetches_uncached_text_channel(self):
        channel=Mock(spec=discord.TextChannel);channel.guild=NS(id=21)
        commands_=[NS(name="drukuj")]
        tree=NS(copy_global_to=Mock(),sync=AsyncMock(return_value=commands_),get_commands=Mock(return_value=commands_))
        bot=NS(get_channel=Mock(return_value=None),fetch_channel=AsyncMock(return_value=channel),tree=tree)
        self.assertEqual(await sync_commands(bot),1)
        self.assertEqual(tree.sync.await_args.kwargs["guild"].id,21)

    async def test_sync_refuses_private_or_non_parent_channels(self):
        for kind in (discord.DMChannel,discord.CategoryChannel,discord.Thread):
            tree=NS(copy_global_to=Mock(),sync=AsyncMock())
            bot=NS(get_channel=Mock(return_value=Mock(spec=kind)),tree=tree)
            with self.subTest(kind=kind),self.assertRaises(ValueError):
                await sync_commands(bot)
            tree.sync.assert_not_awaited()

    async def test_autocomplete_api_failure_returns_no_guesses(self):
        directory=PrinterDirectory(NS(get_printers=AsyncMock(side_effect=OSError())))
        self.assertEqual(await directory.choices("a"),[])


def load_tests(loader, tests, pattern):
    suite=unittest.TestSuite()
    for cls in (SelectionTests,SlashTests):
        suite.addTests(loader.loadTestsFromTestCase(cls))
    for name in RoutingTests.__dict__:
        if name.startswith("test_"):
            suite.addTest(RoutingTests(name))
    return suite
