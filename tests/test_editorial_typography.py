import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSS = (ROOT / "noticias" / "estilos.css").read_text(encoding="utf-8")


class EditorialTypographyTests(unittest.TestCase):
    def test_article_body_has_readable_desktop_measure_and_size(self):
        self.assertIn(".story-content{max-width:68ch;margin-inline:auto}", CSS)
        self.assertIn(".story-content p{font-size:16px;line-height:1.78}", CSS)

    def test_mobile_article_body_does_not_fall_below_15px(self):
        mobile_start = CSS.rfind("@media(max-width:620px)")
        self.assertGreaterEqual(mobile_start, 0)
        mobile_rules = CSS[mobile_start:]
        self.assertIn(".story-content p{font-size:15px;line-height:1.8}", mobile_rules)
        self.assertIn(".story-content li{font-size:15px;line-height:1.7}", mobile_rules)

    def test_vintage_masthead_font_is_preserved(self):
        self.assertIn("UnifrakturMaguntia", CSS)
        self.assertIn("Libre Baskerville", CSS)


if __name__ == "__main__":
    unittest.main()
