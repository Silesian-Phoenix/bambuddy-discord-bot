"""Schemat nazw plików z Discorda: walidacja, normalizacja i nick autora."""
import json
import os
import tempfile
import unittest
import zipfile

import filename_policy as fp


def write_3mf(path, types, project_types=None):
    with zipfile.ZipFile(path, "w") as z:
        if types is not None:
            items = "".join(f'<filament id="{i+1}" type="{t}" color="#FFFFFF"/>' for i, t in enumerate(types))
            z.writestr("Metadata/slice_info.config", f"<config><plate>{items}</plate></config>")
        if project_types is not None:
            z.writestr("Metadata/project_settings.config", json.dumps({"filament_type": project_types}))


P1S = dict(id=4, name="Bambi", model="P1S")


class ParseTests(unittest.TestCase):
    def test_normalizes_parts(self):
        p = fp.parse("p1s_uchwyt kamery_v2_pla-cf.gcode.3mf")
        self.assertEqual((p.model, p.name, p.material), ("P1S", "UchwytKameryV2", "PLACF"))

    def test_pascal_case_lowers_rest_of_word(self):
        self.assertEqual(fp.pascal("MOCOWANIE_gpS anteny"), "MocowanieGpsAnteny")
        self.assertEqual(fp.pascal("żółta-łódź.v2"), "ZoltaLodzV2")

    def test_rejections(self):
        for name in ("test.gcode.3mf", "P1S_PLA.gcode.3mf", "K1_Test_PLA.gcode.3mf",
                     "P1S_Test_NYLON.gcode.3mf", "P1S_Test_PLA.3mf", "P1S_ _PLA.gcode.3mf",
                     "P1S_" + "a" * 41 + "_PLA.gcode.3mf", "P1S_Test_PLA_JakubGurgul.gcode.3mf"):
            with self.subTest(name=name), self.assertRaises(fp.FilenameError):
                fp.parse(name)

    def test_name_limit_is_inclusive(self):
        self.assertEqual(len(fp.parse("A1_" + "a" * 40 + "_PLA.gcode.3mf").name), 40)

    def test_error_explains_pattern(self):
        with self.assertRaises(fp.FilenameError) as ctx:
            fp.parse("test.gcode.3mf")
        self.assertIn(fp.EXAMPLE, str(ctx.exception))


class NickTests(unittest.TestCase):
    def test_nick(self):
        self.assertEqual(fp.nick("Jakub Gurgul"), "JakubGurgul")
        self.assertEqual(fp.nick("Wojciech Łoziński"), "WojciechLozinski")
        self.assertEqual(fp.nick("🔥 Michał 🐱 Kajdas!"), "MichalKajdas")

    def test_fallbacks(self):
        self.assertEqual(fp.nick("🔥🔥", "ritowsky"), "Ritowsky")
        self.assertEqual(fp.nick("", ""), "Discord")
        self.assertEqual(len(fp.nick("a" * 50)), fp.NICK_LIMIT)


class ValidateTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "f.gcode.3mf")

    def tearDown(self):
        self.dir.cleanup()

    def test_full_name(self):
        write_3mf(self.path, ["PLA-CF"])
        self.assertEqual(fp.validate("P1S_uchwyt_kamery_PLA-CF.gcode.3mf", P1S, self.path, "Michał Nowak", "maiki_03"),
                         "P1S_UchwytKamery_PLACF_MichalNowak.gcode.3mf")

    def test_printer_mismatch(self):
        write_3mf(self.path, ["PLA"])
        with self.assertRaises(fp.FilenameError) as ctx:
            fp.validate("A1_Test_PLA.gcode.3mf", P1S, self.path, "X")
        self.assertIn("A1", str(ctx.exception))

    def test_material_mismatch_and_multi_material(self):
        write_3mf(self.path, ["PETG"])
        with self.assertRaises(fp.FilenameError):
            fp.validate("P1S_Test_PLA.gcode.3mf", P1S, self.path, "X")
        write_3mf(self.path, ["PLA", "TPU"])
        with self.assertRaises(fp.FilenameError):
            fp.validate("P1S_Test_PLA.gcode.3mf", P1S, self.path, "X")

    def test_same_material_many_colors_is_one_material(self):
        write_3mf(self.path, ["PLA", "PLA"])
        self.assertTrue(fp.validate("P1S_Test_PLA.gcode.3mf", P1S, self.path, "X"))

    def test_project_settings_fallback_and_unreadable(self):
        write_3mf(self.path, None, ["PETG"])
        self.assertTrue(fp.validate("P1S_Test_PETG.gcode.3mf", P1S, self.path, "X"))
        with open(self.path, "wb") as f:
            f.write(b"not a zip")
        with self.assertRaises(fp.FilenameError):
            fp.validate("P1S_Test_PETG.gcode.3mf", P1S, self.path, "X")


if __name__ == "__main__":
    unittest.main()
