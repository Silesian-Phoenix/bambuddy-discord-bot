"""Nazwa pliku w multipart musi dotrzeć do Bambuddy dosłownie, bez kodowania %XX."""
import unittest

from bambuddy_client import file_form


def disposition(name):
    writer = file_form(b"x", name)()
    return writer._parts[0][0].headers["Content-Disposition"]


class UploadNameTests(unittest.TestCase):
    def test_policy_name_is_sent_verbatim(self):
        self.assertIn('filename="P1S_UchwytKameryV2_PETG_MichalNowak.gcode.3mf"',
                      disposition("P1S_UchwytKameryV2_PETG_MichalNowak.gcode.3mf"))

    def test_legacy_name_is_not_percent_encoded(self):
        header = disposition("[Discord] 2_stanowisko.gcode.3mf")
        self.assertIn("[Discord] 2_stanowisko", header)
        self.assertNotIn("%5B", header)


if __name__ == "__main__":
    unittest.main()
