import unittest
from cards import job_card


class RejectCardTests(unittest.TestCase):
    def test_reason_is_first_field_and_quoted(self):
        job = {"user_id": 1, "approved_by": 2, "filename": "P1S_X_PLA.gcode.3mf",
               "printer_name": "Bambi", "printer_model": "P1S", "size_bytes": 1048576}
        embed = job_card(job, "rejected", detail="Potnij to na ABS\nlub PET-G *pilnie*")
        first = embed.fields[0]
        self.assertEqual(first.name, "📝 Powód odrzucenia")
        self.assertFalse(first.inline)
        self.assertEqual(first.value, "> **Potnij to na ABS**\n> **lub PET-G \\*pilnie\\***")
        self.assertNotIn("Potnij", embed.description)
        self.assertIn("Odrzucił(a)", [f.name for f in embed.fields])

    def test_other_states_keep_detail_in_description(self):
        embed = job_card({"user_id": 1, "filename": "a"}, "retry", detail="błąd")
        self.assertIn("błąd", embed.description)


if __name__ == "__main__":
    unittest.main()
