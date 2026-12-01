import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import refresh_business_radar as radar


class RadarTests(unittest.TestCase):
    def test_normalize_accents(self):
        self.assertEqual(radar.normalize("Belén de Escobar"), "belen de escobar")

    def test_locality_match_all_seven(self):
        examples = [
            ("Belén de Escobar", "La actividad de pymes en Belén de Escobar"),
            ("Garín", "Una empresa abre una planta en Garín, Escobar"),
            ("Ingeniero Maschwitz", "Comercios de Ingeniero Maschwitz"),
            ("Maquinista Savio", "Industria y empleo en Maquinista Savio"),
            ("Matheu", "Un emprendimiento de Matheu, Escobar"),
            ("Loma Verde", "La fábrica de Loma Verde, Escobar"),
            ("24 de Febrero", "El barrio 24 de Febrero suma comercios"),
        ]
        by_name = {loc["name"]: loc for loc in radar.LOCALITIES}
        for name, text in examples:
            with self.subTest(name=name):
                self.assertTrue(radar.locality_match(by_name[name], text))

    def test_business_terms(self):
        self.assertTrue(radar.business_match("Una pyme industrial abrió un comercio"))
        self.assertTrue(radar.business_match("Abrió un centro comercial con locales y supermercado"))
        self.assertTrue(radar.business_match("277 empresas participaron de una ronda de negocios"))
        self.assertTrue(radar.business_match("Una planta industrial abrirá en Garín"))
        self.assertTrue(radar.business_match("Se incorporan emprendimientos locales al mercado"))
        self.assertFalse(radar.business_match("La planta es un emprendimiento de almacenamiento de energía"))
        self.assertFalse(radar.business_match("Obras en una planta de baterías y suspensión de trabajos"))
        self.assertFalse(radar.business_match("Una jornada deportiva y cultural"))
        self.assertFalse(radar.business_match("Jornada solidaria: vecinos transforman espacios comunitarios"))
        self.assertFalse(radar.business_match("Alquilaron una casa para preparar un robo"))

    def test_blocks_aggregator_and_social_urls(self):
        self.assertTrue(radar.valid_feed_item_url("https://news.google.com/rss/articles/abc"))
        self.assertTrue(radar.valid_feed_item_url("https://www.bing.com/news/apiclick.aspx?url=https%3A%2F%2Fexample.com%2Farticle"))
        self.assertFalse(radar.valid_article_url("https://news.google.com/rss/articles/abc"))
        self.assertFalse(radar.valid_article_url("https://facebook.com/empresa"))
        self.assertFalse(radar.valid_article_url("https://www.bing.com/news/apiclick.aspx"))
        self.assertTrue(radar.valid_article_url("https://www.escobar.gob.ar/noticias/empresa"))

    def test_discovery_uses_two_web_rss_providers(self):
        providers = [provider for provider, _ in radar.discovery_feeds(radar.LOCALITIES[0])]
        self.assertEqual(providers, ["Bing News RSS", "Google News RSS"])

    def test_dedupe_keeps_latest_story_per_locality_and_day(self):
        stories = [
            {"id": "old", "locality_slug": "loma-verde", "published_at": "2026-11-30T12:00:00+00:00"},
            {"id": "new", "locality_slug": "loma-verde", "published_at": "2026-11-30T15:00:00+00:00"},
            {"id": "other-day", "locality_slug": "loma-verde", "published_at": "2026-11-29T12:00:00+00:00"},
        ]
        result = radar.dedupe_stories(stories)
        self.assertEqual([s["id"] for s in result], ["new", "other-day"])

    def test_page_metadata_collects_publisher_links(self):
        parser = radar.PageMetadata()
        parser.feed('<html><head><link rel="canonical" href="/nota"></head><body><a href="https://publisher.example/story">Nota</a></body></html>')
        self.assertEqual(parser.links, ["https://publisher.example/story"])
        self.assertEqual(parser.canonical, "/nota")

    def test_parse_feed(self):
        xml = """<?xml version="1.0"?><rss><channel><item>
        <title>Pyme de Garín</title><link>https://example.com/noticia</link>
        <pubDate>Mon, 30 Nov 2026 12:00:00 GMT</pubDate>
        <description>Una empresa local amplía su planta.</description>
        <source url="https://example.com">Medio Local</source>
        </item></channel></rss>"""
        items = radar.parse_feed(xml)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_name"], "Medio Local")
        self.assertIn("Pyme", items[0]["title"])

    def test_home_section_covers_seven_zones_and_escapes(self):
        data = {
            "generated_at_local": "30/11/2026 18:00 ART",
            "stories": [{
                "locality": "Garín", "locality_slug": "garin",
                "title": "Empresa <script>alert(1)</script>",
                "summary": "Descripción segura",
                "source_name": "Medio",
                "source_url": "https://example.com/noticia",
                "published_local": "30/11/2026 17:00",
            }]
        }
        rendered = radar.render_home_section(data)
        for loc in radar.LOCALITIES:
            self.assertIn(loc["name"], rendered)
        self.assertNotIn("<script>alert(1)</script>", rendered)
        self.assertEqual(rendered.count("<article class="), 7)
        self.assertIn("Monitoreo web · cada hora", rendered)


if __name__ == "__main__":
    unittest.main()
