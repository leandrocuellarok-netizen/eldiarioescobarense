import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "territorio" / "mercado-popular.html"
DATA = ROOT / "DATA" / "ESCOBAR" / "mercado-popular-recorridos-2026-12-02.json"


class MarketPopularTerritoryTests(unittest.TestCase):
    def test_guide_covers_the_seven_official_localities(self):
        html = PAGE.read_text(encoding="utf-8")
        expected = [
            "Belén de Escobar", "Garín", "Ingeniero Maschwitz",
            "Maquinista Savio", "Matheu", "Loma Verde", "24 de Febrero",
        ]
        for locality in expected:
            with self.subTest(locality=locality):
                self.assertIn(locality, html)
        self.assertEqual(len(re.findall(r'<article class="locality"', html)), 7)

    def test_source_and_evidence_limitations_are_explicit(self):
        html = PAGE.read_text(encoding="utf-8")
        self.assertIn("https://www.escobar.gob.ar/municipio/mercado-popular/", html)
        self.assertIn("no muestra fecha de última actualización", html)
        self.assertIn("no identifica a los comercializadores", html)
        self.assertIn("no acredita una noticia empresarial", html)
        self.assertIn("02:58:48 ART", html)

    def test_map_links_are_only_used_for_published_points(self):
        html = PAGE.read_text(encoding="utf-8")
        links = re.findall(r'href="(https://www\.google\.com/maps/search/[^"]+)"', html)
        self.assertEqual(len(links), 9)
        self.assertIn("Canesi+290", links[6])
        self.assertTrue(all("Escobar%2C+Buenos+Aires" in link for link in links))

    def test_structured_record_contains_seven_localities_and_consultation_time(self):
        import json
        data = json.loads(DATA.read_text(encoding="utf-8"))
        self.assertEqual(len(data["localities"]), 7)
        self.assertEqual(data["source"]["consulted_at_local"], "02/12/2026 02:58:48 ART")
        self.assertTrue(any(x["name"] == "24 de Febrero" for x in data["localities"]))


if __name__ == "__main__":
    unittest.main()
