"""Regression tests for real command execution and presentation-only color names."""
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from color_names import color_name, color_description, rgb_hex, humanize_ams_text
from print_job import mapping_details
from cogs.commands import CommandsCog


class ColorTests(unittest.TestCase):
    def test_existing_pending_card_gets_names_without_reapproval(self):
        text="Slot 4: PETG #000000 (plik: #161616)"
        self.assertEqual(humanize_ams_text(text),"Slot 4: PETG — czarny (#000000)\nPlik: prawie czarny (#161616)")

    def test_current_color_text_not_processed_twice(self):
        text="Slot 4: PETG — czarny (#000000)\nPlik: prawie czarny (#161616)"
        self.assertEqual(humanize_ams_text(text),text)
    def test_basic_polish_names(self):
        for code, name in {"000000":"czarny","FFFFFF":"biały","FF0000":"czerwony",
            "00FF00":"zielony","0000FF":"niebieski","FFFF00":"żółty",
            "00FFFF":"turkusowy","FF8000":"pomarańczowy","808080":"szary",
            "161616":"prawie czarny"}.items():
            with self.subTest(code=code):self.assertEqual(color_name(code),name)

    def test_ams_alpha_and_lowercase(self):
        self.assertEqual(color_description("#000000FF"),"czarny (#000000)")
        self.assertEqual(color_name("ffffffff"),"biały")
        self.assertEqual(rgb_hex(" #e9d367FF "),"E9D367")

    def test_unknown_does_not_guess_black(self):
        for value in (None,"","?","invalid","FFFFF","000000ZZ",123):
            with self.subTest(value=value):self.assertEqual(color_description(value),"nieznany kolor")

    def test_real_example_uses_actual_ams_color_not_requested_color(self):
        required=[dict(index=0,type="PETG",color="#161616")]
        slots=[dict(slot_idx=3,type="PETG",color="000000FF")]
        mapping,text,changed,fingerprint=mapping_details(required,slots)
        self.assertEqual(mapping,[3])
        self.assertIn("Slot 4: PETG — czarny (#000000)",text)
        self.assertIn("Plik: prawie czarny (#161616)",text)
        self.assertTrue(changed)  # Human names must not weaken consent checks.

    def test_names_do_not_change_confirmation_fingerprint(self):
        import hashlib,json
        from utils import build_ams_mapping
        required=[dict(index=0,type="PETG",color="#161616")]
        slots=[dict(slot_idx=3,type="PETG",color="000000FF")]
        mapping,info,_=build_ams_mapping(required,slots)
        expected=hashlib.sha256(json.dumps([mapping,info],sort_keys=True).encode()).hexdigest()
        self.assertEqual(mapping_details(required,slots)[3],expected)


class StatusTests(unittest.IsolatedAsyncioTestCase):
    async def render(self,slash,values):
        api=NS(get_printer_status=AsyncMock(return_value=values))
        directory=NS(resolve=AsyncMock(return_value=dict(id=2,name="HiHania",model="H2S")))
        cog=CommandsCog(NS(bambuddy=api,printers=directory))
        ctx=NS(interaction=NS(id=1) if slash else None,defer=AsyncMock(),send=AsyncMock())
        await CommandsCog.printer_status.callback(cog,ctx,"2")
        api.get_printer_status.assert_awaited_once_with("2")
        if slash:ctx.defer.assert_awaited_once_with(ephemeral=True)
        else:ctx.defer.assert_not_awaited()
        return ctx.send.await_args.kwargs["embed"]

    async def test_slash_status_real_payload(self):
        embed=await self.render(True,dict(state="RUNNING",progress=53.0,layer_num=40,total_layers=327,remaining_time=150))
        self.assertEqual(embed.title,"🖨️ HiHania (H2S)")
        fields={f.name:f.value for f in embed.fields}
        self.assertEqual(fields["Stan"],"Drukowanie")
        self.assertEqual(fields["Pozostało około"],"2 godz. 30 min")

    async def test_prefix_status_zero_values(self):
        embed=await self.render(False,dict(state="IDLE",progress=0,layer_num=0,total_layers=327,remaining_time=0))
        fields={f.name:f.value for f in embed.fields}
        self.assertEqual(fields["Postęp"],"0%")
        self.assertEqual(fields["Warstwa"],"0 / 327")
        self.assertEqual(fields["Pozostało około"],"0 min")

    async def test_status_missing_telemetry(self):
        embed=await self.render(True,dict(state="OFFLINE",progress=None,remaining_time=None))
        self.assertEqual({f.name:f.value for f in embed.fields},{"Stan":"Offline"})
