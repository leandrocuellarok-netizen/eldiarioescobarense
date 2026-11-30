#!/usr/bin/env python3
"""Actualiza el radar empresarial de La Gaceta desde publicaciones públicas de la web.

No usa ChatGPT, modelos generativos ni claves API. Descubre candidatos mediante Google
News RSS, abre la página original, comprueba metadatos y localidad, y publica fichas
breves atribuidas que enlazan a la fuente. No copia el cuerpo de los artículos.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import json
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "DATA" / "ESCOBAR" / "radar-empresarial.json"
RUNS_FILE = ROOT / "DATA" / "ESCOBAR" / "radar-empresarial-runs.json"
HOME_FILE = ROOT / "index.html"
RADAR_FILE = ROOT / "radar-empresarial" / "index.html"
LOCAL_TZ = ZoneInfo("America/Argentina/Buenos_Aires")
USER_AGENT = "LaGacetaEscobar-WebRadar/1.0 (+https://github.com/leandrocuellarok-netizen/eldiarioescobarense)"
MAX_AGE_DAYS = 45
MAX_FEED_ITEMS = 8
MAX_STORIES = 140
START_MARKER = "<!-- AUTO_BUSINESS_RADAR_START -->"
END_MARKER = "<!-- AUTO_BUSINESS_RADAR_END -->"
REJECTION_COUNTS = {}

LOCALITIES = [
    {"slug": "belen-de-escobar", "name": "Belén de Escobar", "aliases": ["belen de escobar", "belen escobar"], "query": '"Belén de Escobar" (pyme OR pymes OR comercio OR empresa OR industria OR emprendimiento OR negocio)'},
    {"slug": "garin", "name": "Garín", "aliases": ["garin", "garin escobar"], "query": 'Garín Escobar (pyme OR pymes OR comercio OR empresa OR industria OR emprendimiento OR negocio)'},
    {"slug": "ingeniero-maschwitz", "name": "Ingeniero Maschwitz", "aliases": ["ingeniero maschwitz", "maschwitz escobar"], "query": '"Ingeniero Maschwitz" (pyme OR pymes OR comercio OR empresa OR industria OR emprendimiento OR negocio)'},
    {"slug": "maquinista-savio", "name": "Maquinista Savio", "aliases": ["maquinista savio", "maquinista francisco savio"], "query": '"Maquinista Savio" Escobar (pyme OR pymes OR comercio OR empresa OR industria OR emprendimiento OR negocio)'},
    {"slug": "matheu", "name": "Matheu", "aliases": ["matheu escobar", "matheu, escobar"], "query": 'Matheu Escobar (pyme OR pymes OR comercio OR empresa OR industria OR emprendimiento OR negocio)'},
    {"slug": "loma-verde", "name": "Loma Verde", "aliases": ["loma verde", "loma verde escobar"], "query": '"Loma Verde" Escobar (pyme OR pymes OR comercio OR empresa OR industria OR emprendimiento OR negocio)'},
    {"slug": "24-de-febrero", "name": "24 de Febrero", "aliases": ["barrio 24 de febrero", "24 de febrero escobar"], "query": '"24 de Febrero" Escobar (pyme OR pymes OR comercio OR empresa OR industria OR emprendimiento OR negocio)'},
]
BUSINESS_TERMS = (
    "pyme", "pymes", "microempresa", "microempresas", "comercio", "comercios",
    "comerciante", "comercio local", "emprendimientos locales", "emprendedores locales",
    "emprendedores", "productores locales", "negocio local", "negocios locales",
    "local comercial", "locales comerciales", "nuevo local",
    "apertura de local", "centro comercial", "paseo comercial", "shopping", "supermercado",
    "franquicia", "restaurante", "gastronomia", "empresa familiar", "fabrica",
    "planta industrial", "parque industrial", "industria local", "ronda de negocios",
    "feria de emprendedores", "feria comercial", "feria de la familia",
    "puestos comerciales", "mercado popular", "proveedor local", "productor local",
    "inversion privada"
)
BLOCKED_HOSTS = (
    "news.google.", "google.com", "facebook.com", "instagram.com", "x.com",
    "twitter.com", "tiktok.com", "youtube.com", "linkedin.com", "t.me",
    "whatsapp.com", "wikipedia.org", "bing.com"
)


def normalize(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", value.lower()).strip()


def plain_text(value: str) -> str:
    class TextOnly(HTMLParser):
        def __init__(self):
            super().__init__()
            self.parts = []
        def handle_data(self, data):
            self.parts.append(data)
    parser = TextOnly()
    try:
        parser.feed(value or "")
        text = " ".join(parser.parts)
    except Exception:
        text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


class PageMetadata(HTMLParser):
    def __init__(self):
        super().__init__()
        self.meta = {}
        self.canonical = ""
        self.title_parts = []
        self.body_parts = []
        self.links = []
        self.in_title = False
        self.in_body = False
        self.skip_depth = 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or "").lower()
            if key and attrs.get("content"):
                self.meta[key] = attrs["content"].strip()
        elif tag == "link" and "canonical" in (attrs.get("rel") or "").lower():
            self.canonical = attrs.get("href", "").strip()
        elif tag == "a" and attrs.get("href"):
            self.links.append(attrs["href"])
        elif tag == "title":
            self.in_title = True
        elif tag == "body":
            self.in_body = True
        elif tag in ("script", "style", "noscript"):
            self.skip_depth += 1

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        elif tag == "body":
            self.in_body = False
        elif tag in ("script", "style", "noscript") and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        if self.in_body and not self.skip_depth:
            self.body_parts.append(data)


def parse_feed(xml_text: str):
    root = ET.fromstring(xml_text)
    items = []
    for item in root.findall(".//item")[:MAX_FEED_ITEMS]:
        source = item.find("source")
        items.append({
            "title": plain_text(item.findtext("title", "")),
            "url": (item.findtext("link", "") or "").strip(),
            "published": (item.findtext("pubDate", "") or "").strip(),
            "description": plain_text(item.findtext("description", "")),
            "source_name": plain_text(source.text or "") if source is not None else "",
            "source_url": source.get("url", "") if source is not None else "",
        })
    return items


def valid_http_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url or "")
    return parsed.scheme in ("http", "https") and bool(parsed.hostname) and "." in (parsed.hostname or "")


def valid_article_url(url: str) -> bool:
    if not valid_http_url(url):
        return False
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return not any(host == blocked or host.endswith("." + blocked) or blocked in host for blocked in BLOCKED_HOSTS)


def valid_feed_item_url(url: str) -> bool:
    if not valid_http_url(url):
        return False
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return host == "news.google.com" or host == "www.bing.com" or host.endswith(".bing.com") or valid_article_url(url)


def fetch_text(url: str, limit: int = 1_500_000):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/rss+xml,application/xml"})
    with urllib.request.urlopen(request, timeout=22) as response:
        final_url = response.geturl()
        content_type = response.headers.get("Content-Type", "").lower()
        raw = response.read(limit)
        charset = response.headers.get_content_charset() or "utf-8"
    if "html" not in content_type and "xml" not in content_type and content_type:
        raise ValueError("El recurso no devolvió HTML/XML")
    return final_url, raw.decode(charset, errors="replace")


def parse_published(value: str):
    if not value:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(value)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return parsed.astimezone(dt.timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def locality_match(locality, text: str) -> bool:
    normalized = normalize(text)
    return any(normalize(alias) in normalized for alias in locality["aliases"])


def business_match(text: str) -> bool:
    normalized = normalize(text)
    return any(normalize(term) in normalized for term in BUSINESS_TERMS)


def reject_story(reason):
    REJECTION_COUNTS[reason] = REJECTION_COUNTS.get(reason, 0) + 1
    return None


def make_story(locality, item, now):
    published = parse_published(item.get("published", ""))
    if not published:
        return reject_story("fecha_ausente_o_invalida")
    if (now - published).days > MAX_AGE_DAYS or published > now + dt.timedelta(days=1):
        return reject_story("fuera_de_ventana_temporal")

    rss_url = item.get("url", "")
    if not valid_feed_item_url(rss_url):
        return reject_story("url_de_feed_invalida")

    final_url, page = fetch_text(rss_url)
    if not valid_article_url(final_url):
        wrapper = PageMetadata()
        wrapper.feed(page)
        possible_urls = []
        for key in ("url", "u", "r"):
            for value in urllib.parse.parse_qs(urllib.parse.urlparse(rss_url).query).get(key, []):
                possible_urls.append(value)
        possible_urls.extend(urllib.parse.urljoin(final_url, href) for href in wrapper.links)
        resolved = False
        for candidate_url in possible_urls:
            if not valid_article_url(candidate_url):
                continue
            try:
                candidate_final, candidate_page = fetch_text(candidate_url)
            except Exception:
                continue
            if valid_article_url(candidate_final):
                final_url, page, resolved = candidate_final, candidate_page, True
                break
        if not resolved:
            return reject_story("enlace_editorial_no_resuelto")

    parser = PageMetadata()
    parser.feed(page)
    canonical = urllib.parse.urljoin(final_url, parser.canonical) if parser.canonical else final_url
    if not valid_article_url(canonical):
        canonical = final_url
    title = (parser.meta.get("og:title") or parser.meta.get("twitter:title") or " ".join(parser.title_parts) or item.get("title") or "").strip()
    description = (parser.meta.get("og:description") or parser.meta.get("description") or parser.meta.get("twitter:description") or item.get("description") or "").strip()
    body = " ".join(parser.body_parts)
    evidence_text = " ".join((title, description, body[:100000], item.get("title", ""), item.get("description", "")))
    if not title or not description:
        return reject_story("metadatos_editoriales_insuficientes")
    if not locality_match(locality, evidence_text):
        return reject_story("mencion_territorial_no_confirmada")
    business_evidence = " ".join((title, description))
    if not business_match(business_evidence):
        return reject_story("contenido_no_empresarial_en_titular_o_bajada")

    host = urllib.parse.urlparse(canonical).hostname or ""
    source_name = item.get("source_name") or host.removeprefix("www.")
    story_id = hashlib.sha256((locality["slug"] + "|" + canonical).encode("utf-8")).hexdigest()[:20]
    local_published = published.astimezone(LOCAL_TZ)
    return {
        "id": story_id,
        "locality": locality["name"],
        "locality_slug": locality["slug"],
        "title": plain_text(title)[:220],
        "summary": plain_text(description)[:320],
        "source_name": plain_text(source_name)[:100],
        "source_url": canonical,
        "source_domain": host,
        "published_at": published.isoformat(),
        "published_local": local_published.strftime("%d/%m/%Y %H:%M"),
        "discovered_at": now.isoformat(),
        "status": "fuente_publica_accesible",
        "method": item.get("discovery_source", "RSS público") + " + comprobación de página original, metadatos y mención territorial",
    }


def discovery_feeds(locality):
    query = locality["query"]
    bing = "https://www.bing.com/news/search?q=" + urllib.parse.quote(query) + "&format=RSS&setlang=es-AR&cc=AR"
    google_query = query + " when:45d"
    google = "https://news.google.com/rss/search?q=" + urllib.parse.quote(google_query) + "&hl=es-419&gl=AR&ceid=AR:es-419"
    return [("Bing News RSS", bing), ("Google News RSS", google)]

def dedupe_stories(stories):
    """Conserva una sola nota por localidad y fecha para evitar republicar el mismo tema."""
    ordered = sorted(stories, key=lambda s: s.get("published_at", ""), reverse=True)
    kept = []
    seen = set()
    for story in ordered:
        day = (story.get("published_at", "") or "")[:10]
        key = (story.get("locality_slug", ""), day)
        if not day or key in seen:
            continue
        seen.add(key)
        kept.append(story)
    return kept


def latest_by_locality(stories):
    result = {}
    for locality in LOCALITIES:
        matches = [s for s in stories if s.get("locality_slug") == locality["slug"]]
        matches.sort(key=lambda s: s.get("published_at", ""), reverse=True)
        result[locality["slug"]] = matches[0] if matches else None
    return result


def esc(value) -> str:
    return html.escape(str(value or ""), quote=True)


def render_home_section(data) -> str:
    latest = latest_by_locality(data.get("stories", []))
    cards = []
    for locality in LOCALITIES:
        story = latest[locality["slug"]]
        if story:
            cards.append(
                '<article class="article"><div class="label">' + esc(locality["name"]) + ' · Empresas y pymes</div>'
                '<h3><a href="' + esc(story["source_url"]) + '" target="_blank" rel="noopener noreferrer">' + esc(story["title"]) + '</a></h3>'
                '<p>' + esc(story["summary"]) + '</p><p class="leadmeta">Fuente: ' + esc(story["source_name"]) + ' · Publicada: ' + esc(story["published_local"]) + '</p></article>'
            )
        else:
            cards.append(
                '<article class="article"><div class="label">' + esc(locality["name"]) + ' · Empresas y pymes</div>'
                '<h3>Sin nueva publicación empresarial localizada</h3>'
                '<p>La búsqueda automática no encontró una noticia reciente con página original accesible y mención territorial suficiente. El espacio se conserva para evitar inventar cobertura.</p></article>'
            )
    checked = data.get("generated_at_local", "En actualización")
    return (
        START_MARKER + '\n'
        '<section class="section" id="radar-empresarial"><div class="section-title"><h2>Radar empresarial por localidad</h2>'
        '<span>Monitoreo web · cada cinco horas</span></div>'
        '<p>Selección automatizada de publicaciones públicas sobre empresas, pymes, comercios e industria. Cada ficha enlaza a la fuente original; no reproduce el artículo completo.</p>'
        '<div class="newsgrid">' + ''.join(cards) + '</div>'
        '<p class="archive-link"><a href="radar-empresarial/">Ver radar empresarial completo</a> · Última consulta: ' + esc(checked) + ' · <a href="DATA/ESCOBAR/radar-empresarial.json">Datos y trazabilidad</a></p>'
        '</section>\n' + END_MARKER
    )


def render_radar_page(data) -> str:
    latest = latest_by_locality(data.get("stories", []))
    sections = []
    for locality in LOCALITIES:
        story = latest[locality["slug"]]
        if story:
            content = (
                '<article class="archive-item"><div class="tag">Empresas y pymes<br>' + esc(story["published_local"]) + '</div><div>'
                '<h3><a href="' + esc(story["source_url"]) + '" target="_blank" rel="noopener noreferrer">' + esc(story["title"]) + '</a></h3>'
                '<p>' + esc(story["summary"]) + '</p><p>Fuente original: ' + esc(story["source_name"]) + ' (' + esc(story["source_domain"]) + '). '
                'La ficha resume metadatos públicos; no constituye una verificación independiente del hecho.</p></div></article>'
            )
        else:
            content = '<p>No se encontró una publicación empresarial reciente con página original accesible y mención territorial suficiente en la última consulta.</p>'
        sections.append('<section class="archive-group"><h2>' + esc(locality["name"]) + '</h2>' + content + '</section>')
    checked = esc(data.get("generated_at_local", "En actualización"))
    return '''<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Radar empresarial por localidad | La Gaceta de Escobar</title>
<meta name="description" content="Seguimiento automatizado de noticias empresariales, pymes, comercios e industria de las siete zonas de cobertura de Escobar.">
<link rel="stylesheet" href="../noticias/estilos.css"></head>
<body><header class="wrap"><div class="masthead"><div class="edition">Monitoreo de publicaciones públicas · Actualización automática</div>
<a class="brand" href="../index.html">La Gaceta de Escobar</a><p class="motto">Noticias · Negocios · Comunidad</p><div class="rule"></div></div>
<nav class="site-nav"><a href="../index.html">Portada</a><a href="../noticias/">Archivo</a></nav>
<div class="editionline"><span>Radar empresarial</span><span>Consulta: ''' + checked + '''</span><span>Partido de Escobar</span></div></header>
<main class="wrap archive"><p class="kicker">Empresas, pymes y comercios</p><h1>La actividad productiva, localidad por localidad</h1>
<p class="archive-intro">El sistema consulta fuentes públicas de la web mediante Google News RSS, abre las páginas originales y comprueba metadatos, fecha, dominio y mención de la localidad. No utiliza ChatGPT ni modelos generativos. Los enlaces conducen a las publicaciones originales; las descripciones son extractos breves atribuidos. La accesibilidad de una página no equivale a una verificación periodística independiente.</p>
''' + "".join(sections) + '''
<p class="editorial-note">Cobertura objetivo: al menos una noticia empresarial o pyme por zona cuando exista una publicación reciente y verificable. Si no hay evidencia suficiente, el sistema informa la brecha en lugar de inventar una noticia.</p>
<div class="backline"><a href="../index.html">← Volver a la portada</a><a href="../DATA/ESCOBAR/radar-empresarial.json">Consultar datos del radar</a></div></main>
<footer class="footer"><div class="wrap"><a class="brand" href="../index.html">La Gaceta de Escobar</a><p>Radar automatizado desde fuentes públicas de la web.</p></div></footer></body></html>'''


def load_json(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def run():
    now = dt.datetime.now(dt.timezone.utc)
    now_local = now.astimezone(LOCAL_TZ)
    data = load_json(DATA_FILE, {"schema_version": 1, "stories": []})
    stories = [
        story for story in data.get("stories", [])
        if business_match(" ".join((story.get("title", ""), story.get("summary", ""))))
    ]
    known = {s.get("id") for s in stories}
    new_by_locality = {}
    errors = []
    successful_feeds = 0
    checked_items = 0

    feeds_used = []
    for locality in LOCALITIES:
        candidates = []
        for provider, rss_url in discovery_feeds(locality):
            try:
                _, feed_xml = fetch_text(rss_url, limit=800000)
                items = parse_feed(feed_xml)
                successful_feeds += 1
                feeds_used.append(provider)
            except Exception as exc:
                errors.append({"locality": locality["name"], "stage": provider, "error": str(exc)[:240]})
                continue
            for item in items:
                checked_items += 1
                item["discovery_source"] = provider
                try:
                    story = make_story(locality, item, now)
                    if story:
                        candidates.append(story)
                except (urllib.error.URLError, TimeoutError, ValueError, UnicodeError) as exc:
                    errors.append({"locality": locality["name"], "stage": "article", "error": str(exc)[:200]})
                except Exception as exc:
                    errors.append({"locality": locality["name"], "stage": "article", "error": str(exc)[:200]})
            if candidates:
                break
        candidates.sort(key=lambda s: s["published_at"], reverse=True)
        for candidate in candidates:
            if candidate["id"] not in known:
                stories.append(candidate)
                known.add(candidate["id"])
                new_by_locality[locality["slug"]] = candidate["id"]
                break
    if successful_feeds == 0:
        raise RuntimeError("Fallaron las siete consultas RSS; no se modificó la edición publicada.")

    stories.sort(key=lambda s: s.get("published_at", ""), reverse=True)
    stories = dedupe_stories(stories)[:MAX_STORIES]
    latest = latest_by_locality(stories)
    covered = [loc["name"] for loc in LOCALITIES if latest[loc["slug"]]]
    gaps = [loc["name"] for loc in LOCALITIES if not latest[loc["slug"]]]
    data = {
        "schema_version": 1,
        "generated_at": now.isoformat(),
        "generated_at_local": now_local.strftime("%d/%m/%Y %H:%M ART"),
        "source_method": "Bing News RSS + Google News RSS fallback; original publisher page metadata and locality/business keyword checks",
        "uses_chatgpt": False,
        "localities": [loc["name"] for loc in LOCALITIES],
        "coverage": {"with_business_story": covered, "without_eligible_story": gaps},
        "stories": stories,
    }
    write_json(DATA_FILE, data)

    home = HOME_FILE.read_text(encoding="utf-8")
    block = render_home_section(data)
    if START_MARKER not in home or END_MARKER not in home:
        raise RuntimeError("Faltan los marcadores del radar en index.html; se evita sobrescribir la portada.")
    before, rest = home.split(START_MARKER, 1)
    _, after = rest.split(END_MARKER, 1)
    HOME_FILE.write_text(before + block + after, encoding="utf-8")

    RADAR_FILE.parent.mkdir(parents=True, exist_ok=True)
    RADAR_FILE.write_text(render_radar_page(data), encoding="utf-8")

    run_log = load_json(RUNS_FILE, {"schema_version": 1, "runs": []})
    run_log["runs"].append({
        "checked_at": now.isoformat(),
        "checked_at_local": now_local.strftime("%d/%m/%Y %H:%M ART"),
        "feeds_ok": successful_feeds,
        "items_checked": checked_items,
        "new_stories": len(new_by_locality),
        "new_localities": list(new_by_locality.keys()),
        "covered_localities": covered,
        "coverage_gaps": gaps,
        "feeds_used": sorted(set(feeds_used)),
        "rejection_counts": dict(REJECTION_COUNTS),
        "errors": errors[:80],
    })
    run_log["runs"] = run_log["runs"][-200:]
    write_json(RUNS_FILE, run_log)
    print(json.dumps({
        "checked_at_local": data["generated_at_local"],
        "feeds_ok": successful_feeds,
        "items_checked": checked_items,
        "new_stories": len(new_by_locality),
        "covered_localities": covered,
        "coverage_gaps": gaps,
        "errors": len(errors),
        "rejection_counts": dict(REJECTION_COUNTS),
    }, ensure_ascii=False))


if __name__ == "__main__":
    run()
