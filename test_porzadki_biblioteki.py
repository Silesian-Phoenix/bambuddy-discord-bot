"""Plan porządków biblioteki: dekodowanie nazw, katalogi autorów, kolizje."""
import unittest

from scripts.porzadki_biblioteki import authors_by_file, clean_name, plan

FOLDERS = [dict(id=1, name="Discord", parent_id=None), dict(id=2, name="mnowak", parent_id=None),
           dict(id=3, name="Stary wątek", parent_id=None)]


class CleanNameTests(unittest.TestCase):
    def test_decodes_and_strips_prefix(self):
        self.assertEqual(clean_name("%5BDiscord%5D%202_stanowisko.gcode.3mf"), "2_stanowisko.gcode.3mf")
        self.assertEqual(clean_name("%255BDiscord%255D%2520a.gcode.3mf"), "a.gcode.3mf")
        self.assertEqual(clean_name("[Discord] a.gcode.3mf"), "a.gcode.3mf")
        self.assertEqual(clean_name("P1S_A_PLA_X.gcode.3mf"), "P1S_A_PLA_X.gcode.3mf")


class PlanTests(unittest.TestCase):
    def login(self, uid):
        return {30: "mnowak", 31: "kmichalik"}.get(uid)

    def test_plan(self):
        files = [
            dict(id=10, folder_id=1, filename="%5BDiscord%5D%20uchwyt.gcode.3mf"),   # autor znany → mnowak
            dict(id=11, folder_id=1, filename="%5BDiscord%5D%20obcy.gcode.3mf"),     # autor nieznany → tylko nazwa
            dict(id=12, folder_id=3, filename="[Discord] klamra.gcode.3mf"),         # kmichalik, nowy katalog
            dict(id=13, folder_id=2, filename="uchwyt.gcode.3mf"),                   # kolizja w mnowak
            dict(id=14, folder_id=None, filename="moj_plik.3mf"),                    # nie ruszamy
            dict(id=15, folder_id=2, filename="ok.gcode.3mf"),                       # już u autora
        ]
        authors = authors_by_file([dict(file_id="10", user_id=30), dict(file_id=12, user_id=31),
                                   dict(file_id=15, user_id=30), dict(user_id=30)])
        changes = {c["id"]: c for c in plan(files, FOLDERS, authors, self.login)}
        self.assertEqual(set(changes), {10, 11, 12})
        self.assertEqual((changes[10]["new"], changes[10]["to_folder"]), ("uchwyt (2).gcode.3mf", "mnowak"))
        self.assertEqual((changes[11]["new"], changes[11]["to_folder"]), ("obcy.gcode.3mf", None))
        self.assertEqual((changes[12]["new"], changes[12]["to_folder"]), ("klamra.gcode.3mf", "kmichalik"))


if __name__ == "__main__":
    unittest.main()
