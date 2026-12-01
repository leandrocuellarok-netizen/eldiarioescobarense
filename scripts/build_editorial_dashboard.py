#!/usr/bin/env python3
"""Build a source-traceable editorial dashboard from published article pages.

Counts are derived only from permanent HTML article pages in noticias/.
A linked source is recorded as traceability, not as proof of independent verification.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
NEWS_DIR = ROOT / "noticias"
ARCHIVE_FILE = NEWS_DIR / "index.html"
OUTPUT_FILE = ROOT / "DATA" / "ESCOBAR" / "panel-editorial.json"
LOCAL_TZ = ZoneInfo("America/Argentina/Buenos_Aires")

LOCALITIES = (
    "Belén de Escobar",
    "Garín",
    "Ingeniero Maschwitz",
    "Maquinista Savio",
    "Matheu",
    "Loma Verde",
    "24 de Febrero",
)

BUSINESS_CATEGORIES = {
    "comercio y empresas",
    "economia e industria",
    "economia y empresas",
    "economia popular y comercio",
    "industria y empleo",
    "transporte y actividad productiva",
    "comercio local",
    "empresas y sostenibilidad",
}

MONTHS = {
    "enero": 1, "febrero": 2, "marzo": 3, "abril": 4,
    "mayo": 5, "junio": 6, "julio": 7, "agosto": 8,
    "septiembre": 9, "setiembre": 9, "octubre": 10,
    "noviembre": 11, "diciembre": 12,
}


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", value.lower()).strip()


def is_business_category(category: str) -> bool:
    return normalize(category) in BUSINESS_CATEGORIES


class ArticleMetadataParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.capture: str | None = None
        self.parts = {
            "kicker": [],
            "title": [],
            "deck": [],
            "editionline": [],
            "story_meta": [],
        }
        self.full_text: list[str] = []
        self.source_urls: list[str] = []
        self.in_sources = False
        self.evidence_note_present = False

    def handle_starttag(self, tag: str, attrs) -> None:
        attrs = dict(attrs)
        classes = set((attrs.get("class") or "").split())

        if tag == "section" and "sources" in classes:
            self.in_sources = True
        if "editorial-note" in classes:
            self.evidence_note_present = True

        if tag == "a" and self.in_sources:
            href = (attrs.get("href") or "").strip()
            parsed = urlsplit(href)
            if parsed.scheme in {"http", "https"} and parsed.netloc:
                self.source_urls.append(href)

        if tag == "p" and "kicker" in classes:
            self.capture = "kicker"
        elif tag == "h1":
            self.capture = "title"
        elif tag == "p" and "deck" in classes:
            self.capture = "deck"
        elif tag == "div" and "editionline" in classes:
            self.capture = "editionline"
        elif tag == "div" and "story-meta" in classes:
            self.capture = "story_meta"

    def handle_data(self, data: str) -> None:
        self.full_text.append(data)
        if self.capture:
            self.parts[self.capture].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "section" and self.in_sources:
            self.in_sources = False
        if tag == "p" and self.capture in {"kicker", "deck"}:
            self.capture = None
        elif tag == "h1" and self.capture == "title":
            self.capture = None
        elif tag == "div" and self.capture in {"editionline", "story_meta"}:
            self.capture = None


def parse_publication_date(value: str) -> tuple[str | None, str | None]:
    normalized = normalize(value)
    date_match = re.search(
        r"(?:edicion\s+)?(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})",
        normalized,
    )
    if not date_match:
        return None, None

    day = int(date_match.group(1))
    month = MONTHS.get(date_match.group(2))
    year = int(date_match.group(3))
    if not month:
        return None, None

    time_match = re.search(r"publicada\s+(\d{1,2}:\d{2})", normalized)
    if not time_match:
        time_match = re.search(r"\b(\d{1,2}:\d{2})\s*(?:art|hora argentina)", normalized)
    time_known = bool(time_match)
    hour, minute = (map(int, time_match.group(1).split(":")) if time_match else (0, 0))

    try:
        published = dt.datetime(year, month, day, hour, minute, tzinfo=LOCAL_TZ)
    except ValueError:
        return None, None

    label = published.strftime("%d/%m/%Y")
    if time_known:
        label += published.strftime(" %H:%M ART")
    return published.isoformat(), label


def parse_article_html(content: str, filename: str) -> dict:
    parser = ArticleMetadataParser()
    parser.feed(content)

    kicker = " ".join(parser.parts["kicker"]).strip()
    title = " ".join(parser.parts["title"]).strip()
    deck = " ".join(parser.parts["deck"]).strip()
    editionline = " ".join(parser.parts["editionline"]).strip()
    story_meta = " ".join(parser.parts["story_meta"]).strip()
    full_text = " ".join(parser.full_text)

    if not kicker or " · " not in kicker or not title:
        raise ValueError(f"Ficha sin localidad/categoría o título: {filename}")

    kicker_parts = [part.strip() for part in kicker.split(" · ")]
    locality = kicker_parts[0]
    category = kicker_parts[-1]
    location_detail = " · ".join(kicker_parts[1:-1]) or None
    published_at, published_label = parse_publication_date(editionline or story_meta)

    event_match = re.search(
        r"(?:fecha del hecho|fecha del evento|hecho ocurrido)\s*[:\-]\s*(\d{1,2})/(\d{1,2})/(\d{4})",
        normalize(full_text),
    )
    event_date = None
    if event_match:
        try:
            event_date = dt.date(
                int(event_match.group(3)),
                int(event_match.group(2)),
                int(event_match.group(1)),
            ).isoformat()
        except ValueError:
            event_date = None

    source_urls = sorted(set(parser.source_urls))
    normalized_text = normalize(full_text)
    consultation_recorded = (
        "consulta de fuentes" in normalized_text
        or "fuentes consultadas el" in normalized_text
    )

    return {
        "path": filename,
        "title": title,
        "deck": deck,
        "locality": locality,
        "location_detail": location_detail,
        "category": category,
        "published_at": published_at,
        "published_label": published_label,
        "event_date": event_date,
        "source_urls": source_urls,
        "source_count": len(source_urls),
        "consultation_recorded": consultation_recorded,
        "evidence_note_present": parser.evidence_note_present,
        "business_category": is_business_category(category),
    }


def build_dashboard(articles: list[dict]) -> dict:
    source_documented = [a for a in articles if a["source_count"] > 0]
    source_missing = [a for a in articles if a["source_count"] == 0]
    business_localities = []

    by_locality = []
    for name in LOCALITIES:
        local_articles = [a for a in articles if a["locality"] == name]
        local_business = [
            a for a in local_articles
            if a["business_category"] and a["source_count"] > 0
        ]
        if local_business:
            business_localities.append(name)
        by_locality.append({
            "name": name,
            "article_count": len(local_articles),
            "source_documented_count": sum(a["source_count"] > 0 for a in local_articles),
            "business_articles_with_sources": len(local_business),
            "business_coverage": bool(local_business),
        })

    district_articles = [a for a in articles if a["locality"] == "Partido de Escobar"]
    district_business = [
        a for a in district_articles
        if a["business_category"] and a["source_count"] > 0
    ]

    dated = [a for a in articles if a["published_at"]]
    latest = max(dated, key=lambda a: a["published_at"]) if dated else None

    category_counts: dict[str, int] = {}
    for article in articles:
        category_counts[article["category"]] = category_counts.get(article["category"], 0) + 1

    return {
        "schema_version": 1,
        "published_count": len(articles),
        "source_documented_count": len(source_documented),
        "source_missing_count": len(source_missing),
        "consultation_recorded_count": sum(a["consultation_recorded"] for a in articles),
        "evidence_note_count": sum(a["evidence_note_present"] for a in articles),
        "locality_count": len(LOCALITIES),
        "business_coverage_count": len(business_localities),
        "business_coverage_localities": business_localities,
        "business_gaps": [name for name in LOCALITIES if name not in business_localities],
        "district_article_count": len(district_articles),
        "district_business_article_count": len(district_business),
        "latest_publication": (
            {
                "title": latest["title"],
                "locality": latest["locality"],
                "published_at": latest["published_at"],
                "label": latest["published_label"],
                "path": latest["path"],
            }
            if latest else None
        ),
        "by_locality": by_locality,
        "by_category": [
            {"name": name, "count": count}
            for name, count in sorted(
                category_counts.items(),
                key=lambda item: (-item[1], item[0].lower()),
            )
        ],
        "articles": articles,
        "scope_note": (
            "Los conteos se derivan de páginas individuales publicadas en noticias/. "
            "Una fuente enlazada acredita trazabilidad, no verificación independiente. "
            "Las notas de alcance distrital no se asignan a una localidad."
        ),
    }



def parse_archive_group_map(archive_html: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    groups = re.finditer(
        r'<section class="archive-group"><h2>([^<]+)</h2>([\s\S]*?)(?=<section class="archive-group"|</main>)',
        archive_html,
    )
    for group_match in groups:
        locality = group_match.group(1).strip()
        blocks = re.findall(
            r'<article class="archive-item">([\s\S]*?)</article>',
            group_match.group(2),
        )
        for block in blocks:
            href_match = re.search(r'<h3><a href="([^"]+)"', block)
            if not href_match:
                continue
            filename = Path(urlsplit(href_match.group(1)).path).name
            if filename in mapping:
                raise ValueError(f"Nota duplicada en el archivo: {filename}")
            mapping[filename] = locality
    return mapping


def validate_archive_group_map(archive_html: str, articles: list[dict]) -> dict[str, str]:
    mapping = parse_archive_group_map(archive_html)
    article_paths = {article["path"] for article in articles}
    missing = sorted(article_paths - set(mapping))
    extra = sorted(set(mapping) - article_paths)
    mismatches = [
        (article["path"], article["locality"], mapping.get(article["path"]))
        for article in articles
        if mapping.get(article["path"]) != article["locality"]
    ]
    if missing or extra or mismatches:
        raise ValueError(
            "El archivo y las fichas individuales no coinciden. "
            f"Faltan en el índice: {missing}; sobran en el índice: {extra}; "
            f"localidades inconsistentes (ficha, índice): {mismatches}"
        )
    return mapping

def main() -> None:
    if not ARCHIVE_FILE.exists():
        raise FileNotFoundError("No se encontró noticias/index.html")

    articles = []
    for path in sorted(NEWS_DIR.glob("*.html")):
        if path.name == "index.html":
            continue
        articles.append(parse_article_html(path.read_text(encoding="utf-8"), path.name))

    archive_html = ARCHIVE_FILE.read_text(encoding="utf-8")
    archive_count = len(re.findall(r'<article class="archive-item">', archive_html))
    if archive_count != len(articles):
        raise RuntimeError(
            f"El archivo enumera {archive_count} notas, pero hay {len(articles)} páginas individuales. "
            "No se publicará un panel con conteos inconsistentes."
        )
    if not articles:
        raise RuntimeError("No hay páginas individuales para construir el panel.")

    archive_groups = validate_archive_group_map(archive_html, articles)
    dashboard = build_dashboard(articles)
    dashboard["archive_group_match_count"] = len(archive_groups)
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(
        json.dumps(dashboard, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "published_count": dashboard["published_count"],
        "source_documented_count": dashboard["source_documented_count"],
        "source_missing_count": dashboard["source_missing_count"],
        "business_coverage_count": dashboard["business_coverage_count"],
        "business_gaps": dashboard["business_gaps"],
        "latest_publication": dashboard["latest_publication"],
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
