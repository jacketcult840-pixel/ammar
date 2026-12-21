from __future__ import annotations

from dataclasses import dataclass
import html
import unicodedata
import re
from urllib.parse import urlparse, unquote

from bs4 import BeautifulSoup

import config
from http_client import make_session, TIMEOUT
from image_pipeline import PreparedImage, prepare_images
from openai_writer import generate_content
from scraper import scrape_product
from scraper_wordpress import scrape_wordpress_product, clean_image_url
from scraper_shopify import scrape_shopify_product
from scraper_selenium import scrape_product_images, scrape_product_full, looks_like_product_image
from scraper_selenium_shoplectic import scrape_shoplectic_images
from scraper_danezon_images import scrape_danezon_images
from scraper_wilsonjackets import scrape_wilsonjackets_product
from scraper_vanson import scrape_vanson_product


# ==========================================================
# FINAL MATERIAL-BASED PRODUCT PRICING
# ==========================================================
# Source website price is intentionally IGNORED.
# More-specific materials MUST stay above generic ones.

MATERIAL_PRICE_RULES = [
    (("shearling",), "159"),
    
    (("faux and genuine leather", "faux & genuine leather", "faux/genuine leather"), "159"),
    (("lambskin leather",), "159"),
    (("real lambskin leather",), "159"),
    (("100% lambskin leather",), "159"),
    (("100% real lambskin leather",), "159"),
    (("suede leather",), "159"),
    (("faux leather",), "159"),
    (("leather",), "159"),

    (("cotton polyester", "cotton & polyester", "cotton/polyester", "cotton-polyester"), "99"),

    (("wool",), "109"),
    (("Wool+synthetic Leather Sleeves",), "109"),
    (("cotton",), "99"),
    (("fleece",), "89"),
    (("parachute",), "99"),
    (("suiting",), "109"),
    (("denim",), "99"),
    (("satin",), "99"),
    (("polyester",), "99"),
    (("velvet",), "109"),
    (("corduroy",), "109"),
    (("sequin",), "129"),
    (("fur",), "169"),
    (("suede",), "129"),
    (("puffer",), "99"),
]

DEFAULT_MATERIAL_PRICE = None


def _material_from_specs(spec_text: str) -> str:
    for raw_line in (spec_text or "").splitlines():
        line = raw_line.strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key.strip().lower() == "material":
            return value.strip()
    return ""


def _price_from_material(spec_text: str) -> tuple[str, str]:
    material = _material_from_specs(spec_text)

    # Material detect na ho to bhi product upload ho:
    # default price = 99
    if not material:
        return "99", "Unknown"

    material_lower = re.sub(r"\s+", " ", material).strip().lower()

    for keywords, configured_price in MATERIAL_PRICE_RULES:
        if any(keyword.lower() in material_lower for keyword in keywords):
            return str(configured_price).strip(), material

    # Material mila lekin uska rule nahi mila to bhi 99
    if DEFAULT_MATERIAL_PRICE is not None and str(DEFAULT_MATERIAL_PRICE).strip():
        return str(DEFAULT_MATERIAL_PRICE).strip(), material

    return "99", material


_URL_ACRONYMS = {
    "fc": "FC", "nfl": "NFL", "nba": "NBA", "wwe": "WWE", "ufc": "UFC",
    "mlb": "MLB", "nhl": "NHL", "f1": "F1", "tv": "TV", "usa": "USA",
    "uk": "UK", "nyc": "NYC", "dc": "DC",
}


def _title_from_url(url: str) -> str:
    """Last-resort title fallback. This prevents title scraping from blocking uploads."""
    try:
        path = urlparse(url).path.rstrip("/")
        slug = unquote(path.split("/")[-1] if path else "").strip()
    except Exception:
        slug = ""

    slug = re.sub(r"[-_]+", " ", slug)
    slug = re.sub(r"\\s+", " ", slug).strip()
    if not slug:
        return "Product"

    words = []
    for word in slug.split():
        low = word.lower()
        if low in _URL_ACRONYMS:
            words.append(_URL_ACRONYMS[low])
        elif re.fullmatch(r"\\d+", word):
            words.append(word)
        else:
            words.append(word[:1].upper() + word[1:])
    return " ".join(words)


@dataclass(slots=True)
class PreparedProduct:
    source_url: str
    source_type: str
    title: str
    price: str
    description: str
    short_description: str
    spec_text: str
    meta_description: str
    gender: str
    image_urls: list[str]
    prepared_images: list[PreparedImage]


def _emit(log, message: str):
    if log:
        log(message)


def _merge(primary: dict, fallback: dict) -> dict:
    result = dict(primary or {})

    for key in ("title", "price", "desc", "short_desc", "spec_text", "gender_hint", "canonical_url"):
        current = result.get(key)

        if (not current or current == "0") and fallback.get(key):
            result[key] = fallback[key]

    if not result.get("images") and fallback.get("images"):
        result["images"] = fallback["images"]

    return result


def _extract_spec_text(data: dict) -> str:
    """
    Extract plain specification text from scraper data.
    """

    spec_text = (data.get("spec_text") or "").strip()

    if spec_text:
        return spec_text

    short = data.get("short_desc") or ""

    return (
        short
        .replace("<strong>Product Specifications:</strong><br><br>", "")
        .replace("<strong>Product Specifications:</strong><br/>", "")
        .replace("<strong>Product Specifications:</strong>", "")
        .replace("<br/>", "\n")
        .replace("<br />", "\n")
        .replace("<br>", "\n")
        .strip()
    )


# Repair individual broken UTF-8 sequences without re-encoding valid names.
def _clean_product_text(value):
    text = html.unescape(html.unescape(str(value or "")))
    def repair(match):
        chunk = match.group()
        for encoding in ("cp1252", "latin1"):
            try:
                return chunk.encode(encoding).decode("utf8")
            except UnicodeError:
                continue
        return chunk
    for _ in range(2):
        text = re.sub(r"(?:[ÂÃ][^\x00-\x7f]|[âï][^\x00-\x7f]{2}|ð[^\x00-\x7f]{3})", repair, text)
    text = re.sub(r"Â(?=\s|$)|[\ufeff\u200b\u00ad\ufffd]", "", text)
    text = unicodedata.normalize("NFC", text).translate(str.maketrans("‐‑‒–—−：", "------:"))
    text = re.sub(r"\s+", " ", text).strip()
    for pattern, replacement in (
        (r"denin|denen|dennim|denimn", "Denim"),
        (r"poliest|polyster|poliester|polyestar|poliyester|polyestr", "Polyester"),
        (r"viscos|viscouse|viscoze|vicos[e]?", "Viscose"),
        (r"linning|lininig|lineing|linnig", "Lining"),
        (r"lether|leathar|leatherr", "Leather"),
        (r"fleese|flecce", "Fleece"),
        (r"jaket|jackte|jackett", "Jacket"),
        (r"hoodiee|hoddie", "Hoodie"),
    ):
        text = re.sub(r"\b(?:" + pattern + r")\b", replacement, text, flags=re.I)
    return text


def _spec_value(label, value):
    value = re.sub(r"\s+([,.;])", r"\1", value).strip(" :;.")
    if label == "Inner":
        if re.fullmatch(r"(?:soft )?(?:viscose|fur|faux fur|polyester|satin|cotton|sherpa|fleece)(?: (?:inner )?lining)?",value,re.I):
            return re.sub(r"^(?:soft )?| (?:inner )?lining$", "", value, flags=re.I).title() + " Lining"
    if label == "Front":
        if re.fullmatch(r"pull[ -]?over(?: style)?(?: closure)?",value,re.I):
            return "Pullover Closure"
        if re.fullmatch(r"frog(?: style)?(?: closure)?",value,re.I):
            return "Frog Closure"
    if label == "Collar":
        if re.fullmatch(r"hood(?:ed)?(?: style)?(?: collar)?",value,re.I):
            return "Hooded Collar"
        if re.fullmatch(r"stand[ -]*up(?:[ -]+style)?(?:[ -]+collar)?",value,re.I):
            return "Stand Up Collar"
    if label == "Cuffs":
        if re.fullmatch(r"rib(?:bed)?[ -]*knit(?:ted)?(?: style)?(?: cuffs?)?",value,re.I):
            return "Rib Knit Cuffs"
        if re.fullmatch(r"elastic(?:ated)?(?: cuffs?)?",value,re.I):
            return "Elastic Cuffs"
    if label == "Pockets":
        value = re.sub(r"\b(?:two|2)\s+(?:side(?: front)?|front side)\s+pockets?\b",
                       "Two Side Pockets",value,flags=re.I)
        value = re.sub(r"\b(two|three|four|[2-9])((?: (?:side|front|inside|outside|inner|outer|chest|waist|zippered))*) pocket\b",
                       r"\1\2 Pockets",value,flags=re.I)
        value = re.sub(r"\b(one|1) ((?:inside |inner |chest )?)pockets\b",r"\1 \2Pocket",value,flags=re.I)
    return value


def _pocket_phrase(phrase):
    # Only supply the omitted noun for a counted pocket location.
    match = re.fullmatch(
        r"(one|two|three|four|five|six|\d+)"
        r"((?: (?:side|front|back|waist|outer|inner|outside|inside|chest|lower|upper|"
        r"vertical|horizontal|entry|patch|flap|welt|slant|slanted|hand|zippered|zip|"
        r"small|large|buttoned|kangaroo|sleeve))*)(?: pockets?)?", phrase, re.I)
    if not match or not (match[2] or re.search(r"\bpockets?$", phrase, re.I)):
        return phrase
    noun = "Pocket" if match[1].lower() in ("one", "1") else "Pockets"
    return match[1] + match[2] + " " + noun


# Corrections are field-specific. Never fuzzy-match names, quantities or codes.
_SPEC_WORDS = {
    "Material": "fabric leather polyester viscose cotton fleece denim satin velvet woolen woollen suede corduroy shearling faux genuine synthetic parachute nylon cashmere tweed canvas sherpa sequin sequins suiting spandex acrylic lambskin cowhide sheepskin fur quilted knitted linen rayon",
    "Inner": "internal viscose lining fabric fleece satin silk polyester cotton sherpa shearling quilted padded mesh nylon breathable thermal synthetic rayon",
    "Front": "closure zipper zippered button buttoned buttons fastening pullover toggle placket double single breasted asymmetrical snap magnetic concealed front style",
    "Collar": "collar hooded detachable removable adjustable lapel notched peak peaked mandarin rounded neckline shirt stand spread pointed turndown funnel shawl ribbed knitted style",
    "Pockets": "pocket pockets outside inside inner outer waist front chest side zippered zipper slanted vertical horizontal kangaroo buttoned patch flap",
    "Sleeves": "sleeves sleeve length leather raglan full short sleeveless knitted ribbed elastic cuffs",
    "Cuffs": "cuffs cuff knitted knit ribbed elastic elasticated adjustable buttoned buttons zipper zippered rounded straight style",
    "Color": "black white blue grey gray green yellow orange purple maroon brown beige charcoal burgundy navy silver golden turquoise multicolor combination",
}
_SPEC_FIXES = {
    "Material": {"jenuine":"genuine", "leathre":"leather", "polyster":"polyester",
                 "deniem":"denim", "cottonn":"cotton"},
    "Inner": {"visocse":"viscose", "viscosee":"viscose", "viscosefabric":"viscose fabric",
              "viscoselining":"viscose lining", "innerlining":"inner lining"},
    "Pockets": {"pokets":"pockets", "pocktes":"pockets", "pockt":"pocket",
                "twoside":"two side", "twooutside":"two outside", "oneinside":"one inside"},
    "Front": {"zipp":"zip", "zip":"zip", "ziper":"zipper", "buton":"button",
              "frontzipper":"front zipper", "zipperclosure":"zipper closure"},
    "Collar": {"laple":"lapel", "hodded":"hooded", "hoodedcollar":"hooded collar"},
    "Cuffs": {"cuf":"cuff", "cufs":"cuffs", "knited":"knitted", "ribknit":"rib knit"},
    "Sleeves": {"fulllength":"full length", "fullsleeves":"full sleeves"},
    "Color": {"balck":"black", "blak":"black", "blu":"blue", "whte":"white", "navyblue":"navy blue"},
}


def _near_spec_word(token, vocabulary):
    """One insertion, omission or adjacent transposition, only if unambiguous."""
    if len(token) < 5 or len(token) > 24 or token in vocabulary:
        return token
    if token.endswith("s") and token[:-1] in vocabulary:
        return token
    candidates = set()
    for target in vocabulary:
        if len(target) < 5 or abs(len(target) - len(token)) > 1:
            continue
        if len(token) != len(target):
            longer, shorter = sorted((token, target), key=len, reverse=True)
            if any(longer[:i] + longer[i+1:] == shorter for i in range(len(longer))):
                candidates.add(target)
        elif any(token[:i] + token[i:i+2][::-1] + token[i+2:] == target
                 for i in range(len(token)-1)):
            candidates.add(target)
    return next(iter(candidates)) if len(candidates) == 1 else token


def _repair_spec_value(label, text):
    words = _SPEC_WORDS.get(label, "").split()
    fixes = _SPEC_FIXES.get(label, {})
    def repair(m):
        token = m.group()
        key = token.lower()
        if key in fixes:
            return fixes[key]
        if key in {"washed", "lining", "lined", "quilt", "button", "buttons", "pocket",
                   "pockets", "length", "sleeve", "sleeves", "front", "cuffs", "knit",
                   "cotton", "satin", "cream", "blues", "greens", "browns", "whites",
                   "black", "blacks", "silky", "suede", "layer", "chain", "classic"}:
            return token
        corrected = _near_spec_word(key, words)
        return token if corrected == key else corrected
    text = re.sub(r"\b[a-zA-Z]+\b", repair, text)
    text = re.sub(r"\s+%", "%", text)
    text = re.sub(r"(?i)(\d)\s*gsm\b", r"\1 GSM", text)
    text = re.sub(r"(?<=%)(?=[a-zA-Z])", " ", text)
    text = re.sub(r"\s*,+(?!\d)\s*", ", ", text)
    text = re.sub(r"(?i)\b(and|with)(?:\s+\1)+\b", r"\1", text)
    if words:
        text = re.sub(r"\b(" + "|".join(words) + r")(?:\s+\1)+\b", r"\1", text, flags=re.I)
    return text.strip()


def _spec_rows(lines, aliases):
    """Recover compact labels, pasted lists and inconsistent delimiters."""
    compact = {k.replace(" ", ""): k for k in aliases}
    compact.update({"materail":"material", "matrial":"material", "metarial":"material",
                    "materal":"material", "materiel":"material", "matirial":"material",
                    "innner":"inner", "iner":"inner", "clouser":"closure", "closer":"closure",
                    "coller":"collar", "colar":"collar", "collar":"collar", "colour":"colour",
                    "colr":"color", "clr":"color", "colore":"color", "colourr":"colour",
                    "pockests":"pockets", "pokets":"pockets", "pockt":"pocket",
                    "sleevs":"sleeves", "sleves":"sleeves", "cufs":"cuffs", "cuf":"cuff",
                    "frnt":"front", "font":"front", "linning":"lining", "fabirc":"fabric"})
    canonical = {k.replace(" ", "") for k in aliases}
    labels = "|".join(re.escape(k) for k in sorted(set(aliases) | set(compact), key=len, reverse=True))
    # Consume the complete label so "Inner Lining" never becomes two fields.
    markers = re.compile(r"(?i)(?<!\w)(?:" + labels + r")\s*[:=]")
    prefix = re.compile(r"(?i)^(" + labels + r")\s+(.+)$")
    def separate(line):
        for chunk in re.split(r"\s*[;•▪|]+\s*(?=[a-zA-Z ]{2,32}\s*[:=])", line):
            start = 0
            for hit in markers.finditer(chunk):
                if hit.start() and re.search(r"[:=]", chunk[start:hit.start()]):
                    yield chunk[start:hit.start()].rstrip(" ,")
                    start = hit.start()
            yield chunk[start:]
    waiting = False
    for line in lines:
        line = re.sub(r"^(?:\(?\d{1,2}[.)]\s*|[✓✔•▪*]+\s*)", "", line)
        line = re.sub(r"(?i)^product specifications?\s*[:\-]?\s*", "", line)
        if re.fullmatch(r"(?i)(?:trousers?|pants?|joggers?|bottoms?) specifications?\s*:?", line):
            yield line
            continue
        for part in separate(line):
            part = part.strip(" *;|")
            if not part:
                continue
            match = re.match(r"^([a-zA-Z ._/()-]{1,38}?)\s*[:=|]+\s*[:=\-]*\s*(.*)$",part)
            if not match:
                match = re.match(r"^([a-zA-Z ._/]{1,38}?)\s*-+\s*(.*)$",part)
            previous = waiting
            waiting = False
            if match:
                raw, val = match.groups()
                key = re.sub("[^a-z]", "", raw.lower())
                if key not in compact:
                    key = _near_spec_word(key, canonical)
                if key in compact:
                    waiting = not val.strip()
                    yield compact[key] + ": " + val
                    continue
            if part.lower() in aliases and not previous:
                waiting = True
            if not previous and ":" not in part and "=" not in part and part.lower() not in aliases:
                pair = prefix.match(part)
                if pair and pair[2].strip():
                    yield pair[1] + ": " + pair[2].strip()
                    continue
            yield part


def _display_spec(label, raw):
    """Standardize only specification values, keeping numbers and garment details."""
    raw = _clean_product_text(raw).replace("＆", "&")
    raw = re.sub(r"\s*(?:&|＆|\band\b)\s*", " and ", raw, flags=re.I)
    raw = _repair_spec_value(label, raw)
    raw = re.sub(r"(?i)\b(gore)[ -]tex\b", "GORE-TEX", raw)
    raw = re.sub(r"(?i)\b([23-9])xl\b", lambda m: m[0].upper(), raw)
    raw = re.sub(r"\s*\|\s*", " | ", raw)
    value = re.sub(r"\s+([,.;])", r"\1", raw).strip(" :;.,")
    if label in ("Front", "Collar", "Cuffs", "Pockets", "Sleeves"):
        value = re.sub(r"(?<=[A-Za-z])\s*-\s*(?=[A-Za-z])", " ", value)
    value = re.sub(r"\b(collar|closure|cuffs?|pockets?|lining|sleeves?)(?:\s+\1)+\b",
                   r"\1", value, flags=re.I)
    if label in ("Cuffs", "Collar", "Sleeves"):
        value = re.sub(r"\brib(?:bed)?\s*knit(?:ted)?(?: style)?\b", "Rib Knit", value, flags=re.I)
        value = re.sub(r"\bopen him\b", "Open Hem", value, flags=re.I)
        value = re.sub(r"\b(lapel|rounded|open hem|elastic|stand up) style (?=collar|cuffs?)",
                       r"\1 ", value, flags=re.I)
    if label == "Inner" and re.fullmatch(r"(?:soft )?viscose fabric(?: lining)?", value, re.I):
        value = "Viscose Lining"
    if label == "Front":
        value = re.sub(r"\bfont closure\b", "Front Closure", value, flags=re.I)
        value = re.sub(r"\b(buttons?|buttoned|zipper|zip|toggle|snap|frog|pullover)"
                       r"(?: style)?(?: front)? closure$", r"\1 Closure", value, flags=re.I)
    value = _spec_value(label, value)
    if label == "Collar":
        if re.fullmatch(r"(?:[\w ]+ )?(?:lapels?|stand|mandarin|shirt style|turn down|spread|band|shawl|erect|biker style|snap tab|pointed|high neck|mock neck|rib knit)",value,re.I):
            value = re.sub(r"lapels$", "Lapel", value, flags=re.I) + " Collar"
    elif label == "Front":
        if re.fullmatch(r"(?:(?:single|double|two|three|four|one|[1-9]|snap|press|full|front|hidden|asymmetric|asymmetrical|buttoned|zipper|zip|and|with|breasted|storm flap) )*(?:buttons?|buttoned|zipper|zip|snap|snaps|toggle|hook and loop|hook and eye)(?: style)?", value, re.I):
            value = re.sub(r" style$", "", value, flags=re.I) + " Closure"
    elif label == "Cuffs":
        match = re.fullmatch(r"(one|two|three|four|five|six|\d+) buttons? (?:details?|detailing)",value,re.I)
        if match:
            value = match[1] + " Button Cuffs"
        elif re.fullmatch(r"(?:(?:[\w ]+) )?(?:button|buttoned|open hem|zipper|zippered|ribbed|elasticated|faux fur|straight|adjustable|snap tab)",value,re.I) and not re.search(r"\bcuffs?\b",value,re.I):
            value += " Cuffs"
        value = re.sub(r"\bcuff$", "Cuffs", value, flags=re.I)
    elif label == "Pockets":
        value = re.sub(r"\b(two|three|four|five|six|[2-9])((?: (?:flap|side|entry|front|chest|waist|inside|inner|outside|outer|welt|zip|zippered|hand|patch))*) pocket\b",
                       r"\1\2 Pockets", value, flags=re.I)
        value = re.sub(r"\b(one|1) ((?:(?:chest|inside|inner|flap|welt|front|zippered) )*)pockets\b",
                       r"\1 \2Pocket", value, flags=re.I)
        value = " and ".join(_pocket_phrase(part) for part in value.split(" and "))
    def word(match):
        token = match.group()
        key = token.lower()
        if key in {"dwr","upf","pe","pbt","tpr","pet","pu","pvc","ykk","eva","uv","tpu","gsm","xxl","xl","xxs","xs","rpet","upf"}:
            return token.upper()
        if key == "and" or match.start() and key in {"as","or","with","of","in","on","for","at","to","a","an","the"}:
            return key
        if token in ("GORE", "TEX", "Gore", "Thinsulate", "Lycra", "Spandex"):
            return token
        return token[:1].upper() + token[1:].lower()
    return re.sub(r"\b[^\W\d_]+(?:['’][^\W\d_]+)*\b", word, value)


def _spec_lines(raw):
    if re.search(r"</?(?:strong|b|span|p|div|ul|ol|li|br|table|tr|td|th|dl|dt|dd|em)\b", raw,re.I):
        soup = BeautifulSoup(raw, "lxml")
        for tag in soup.select("script, style"):
            tag.decompose()
        for tag in soup.select("br"):
            tag.replace_with("\n")
        for row in soup.select("tr"):
            cells = [cell.get_text(" ",strip=True) for cell in row.select("th,td")]
            if len(cells) >= 2:
                row.replace_with("\n" + cells[0].rstrip(":") + ": " + " ".join(cells[1:]) + "\n")
        for tag in soup.select("li,p,div,dd,dt"):
            tag.insert_before("\n")
            tag.insert_after("\n")
        raw = soup.get_text(" ")
    raw = re.sub(r"[\uff01-\uff5e]", lambda m: chr(ord(m[0]) - 0xfee0), raw)
    for line in raw.splitlines():
        line = _clean_product_text(line).lstrip("•*-·▪✓✔ ")
        if line:
            yield line


def _normalize_specs_order(spec_text: str, *, title: str = "") -> str:
    order = [
        "Material",
        "Inner",
        "Front",
        "Collar",
        "Pockets",
        "Sleeves",
        "Cuffs",
        "Color",
    ]

    aliases = {
        "material": "Material",

        "inner": "Inner",
        "inner lining": "Inner",
        "lining": "Inner",
        "internal": "Inner",
        "internal lining": "Inner",
        "interior": "Inner",
        "interior lining": "Inner",

        "front": "Front",
        "front closure": "Front",
        "closure": "Front",

        "collar": "Collar",
        "collar style": "Collar",

        "pocket": "Pockets",
        "pockets": "Pockets",
        "pocket style": "Pockets",
        "pockets style": "Pockets",

        "sleeve": "Sleeves",
        "sleeves": "Sleeves",
        "sleeve style": "Sleeves",
        "sleeves style": "Sleeves",

        "cuff": "Cuffs",
        "cuffs": "Cuffs",
        "cuff style": "Cuffs",
        "cuffs style": "Cuffs",

        "color": "Color",
        "colour": "Color",
    }

    aliases.update({"outer material":"Material","external material":"Material",
                    "fabric":"Material","external":"Material","shell material":"Material",
                    "inner material":"Inner","inner linning":"Inner","inner fabric":"Inner",
                    "front style":"Front","closure type":"Front","front closure style":"Front",
                    "coller":"Collar","collar type":"Collar","pocktes":"Pockets",
                    "colur":"Color","colors":"Color","colours":"Color"})
    aliases.update({"outer shell":"Material", "exterior":"Material", "outer":"Material",
                    "external fabric":"Material", "fabric material":"Material",
                    "inner layer":"Inner", "lining material":"Inner", "inside lining":"Inner",
                    "front fastening":"Front", "fastening":"Front", "closure style":"Front",
                    "front closure type":"Front", "front design":"Front",
                    "neckline":"Collar", "collar design":"Collar", "sleeve length":"Sleeves",
                    "sleeves length":"Sleeves", "sleeve cuffs":"Cuffs", "cuff type":"Cuffs",
                    "pocket type":"Pockets", "pocket details":"Pockets", "colourway":"Color",
                    "colorway":"Color", "colour combination":"Color", "color combination":"Color"})
    found = {}
    pending = None
    trousers = []
    lower_section = False
    lines = list(_spec_rows(_spec_lines(spec_text or ""), aliases))
    # Some list-only scrapers omit the trouser heading. Avoid inferring a
    # separate garment from a repeated material alone.
    if re.search(r"\btrack[\s-]*suits?\b", title, re.I):
        starts = [i for i, line in enumerate(lines) if re.match(r"^material\s*:", line, re.I)]
        if len(starts) == 2:
            split = starts[1]
            if (any(re.match(r"^(?:collar|front|closure)\s*:", x, re.I) for x in lines[:split])
                    and any(re.match(r"^(?:length|waist)\s*:", x, re.I) for x in lines[split:])
                    and not any(re.search(r"specifications?", x, re.I) for x in lines)):
                lines.insert(split, "Trouser Specifications:")
    for line in lines:
        if re.fullmatch(r"(?:trousers?|pants?|joggers?|bottoms?) specifications?\s*:?", line, re.I):
            lower_section = True
            pending = None
            continue
        if lower_section:
            trousers.append(line)
            continue
        match = re.match(r"^([^:\-]{1,36}?)\s*[:\-]+\s*(.*)$",line)
        if pending and ":" not in line:
            key, value = pending, line
        elif match and match[1].strip().lower() in aliases:
            key, value = match[1].strip().lower(), match[2].strip()
        elif line.lower() in aliases:
            pending = line.lower()
            continue
        else:
            pending = None
            continue
        pending = None
        if not value:
            pending = key
            continue
        label = aliases[key]
        if label == "Sleeves":
            parts = re.fullmatch(r"(.+?\bsleeves?)\s*(?:&|and|with)\s*(.+?\bcuffs?)", value, re.I)
            if parts:
                value = parts[1]
                found.setdefault("Cuffs", _display_spec("Cuffs", parts[2]))
        value = _display_spec(label,value)
        if value and (label not in found or key in ("front","front closure")):
            found[label] = value

    material = found.get("Material","").lower()
    if "Inner" not in found and "fleece" not in material and "denim" not in material:
        found["Inner"] = "Polyester Lining"

    final_lines = []

    for label in order:
        value = found.get(label)

        if value:
            final_lines.append(f"{label}: {value}")

    if trousers:
        lower = []
        for line in trousers:
            key, sep, raw = line.partition(":")
            label = aliases.get(key.strip().lower(), key.strip().title())
            if sep and raw.strip() and label in order + ["Length", "Waist", "Hem", "Fit"]:
                entry = f"{label}: {_display_spec(label, raw)}"
                if entry not in lower:
                    lower.append(entry)
        if lower:
            final_lines.extend(["Trouser Specifications:", *lower])
    return "\n".join(final_lines)


def _force_polyester_lining(spec_text: str) -> str:
    """
    Compatibility wrapper.

    Old pipeline code calls this function.
    It now also fixes the complete specification order.
    """

    return _normalize_specs_order(spec_text)


def _build_short_description(spec_text: str) -> str:
    if not spec_text:
        return ""

    return (
        "<strong>Product Specifications:</strong><br><br>"
        + html.escape(spec_text, quote=False).replace("\n", "<br>")
    )


def _simple_image_fallback(url: str) -> list[str]:
    try:
        session = make_session()

        response = session.get(
            url,
            timeout=TIMEOUT
        )

        response.raise_for_status()

        soup = BeautifulSoup(
            response.text,
            "lxml"
        )

        from gallery_images import gallery
        return gallery(soup, url)

    except Exception:
        return []


def _infer_gender_from_text(title: str, specs: str = "") -> str | None:
    """Use only strong ecommerce gender wording.

    Bare words such as "man" / "woman" are intentionally NOT used, because
    titles like "Ice Cream Man" or "Wonder Woman" are character names, not
    reliable product-gender signals.
    """
    text = f"{title} {specs}".lower()

    women_patterns = [
        r"\bwomen['’]s\b", r"\bwomens\b", r"\bladies\b",
        r"\bfemale\b", r"\bfor women\b", r"\bfor ladies\b",
    ]
    men_patterns = [
        r"\bmen['’]s\b", r"\bmens\b", r"\bmale\b",
        r"\bfor men\b", r"\bgentlemen['’]s\b",
    ]

    if any(re.search(pattern, text, re.I) for pattern in women_patterns):
        return "Women"
    if any(re.search(pattern, text, re.I) for pattern in men_patterns):
        return "Men"
    return None


def _detect_gender_from_html(url: str) -> str:
    """Fallback to the actual WooCommerce variation form parser."""
    try:
        hint = (scrape_wordpress_product(url) or {}).get("gender_hint")
        return hint if hint in ("Men", "Women", "Unisex") else "Unisex"
    except Exception:
        return "Unisex"


def _clean_description_content(value: str) -> str:
    """
    Remove ONLY an unwanted leading description label from scraped content.

    Examples removed:
        Description
        Description:
        Description -
        Product Description
        Product Description:
        **Description:**

    The actual description text and existing HTML structure are preserved.
    """
    if not value:
        return ""

    value = str(value).strip()

    # ----------------------------------------------------------
    # HTML description
    # ----------------------------------------------------------
    if "<" in value and ">" in value:
        try:
            soup = BeautifulSoup(value, "lxml")

            # First remove a standalone heading/label such as:
            # <h2>Description</h2>
            # <strong>Product Description:</strong>
            for tag in list(
                soup.find_all(
                    ["h1", "h2", "h3", "h4", "h5", "h6", "strong", "b", "p", "div"]
                )
            ):
                text = re.sub(
                    r"\s+",
                    " ",
                    tag.get_text(" ", strip=True)
                ).strip()

                if re.fullmatch(
                    r"(?:\*{0,2})?(?:product\s+)?description(?:\*{0,2})?\s*[:\-]?",
                    text,
                    flags=re.IGNORECASE,
                ):
                    tag.decompose()

            # Then clean a label attached to the beginning of actual text:
            # <h2>Description Dream To You...</h2>
            # becomes:
            # <h2>Dream To You...</h2>
            for node in soup.find_all(string=True):
                original = str(node)

                if not original.strip():
                    continue

                cleaned = re.sub(
                    r"^\s*(?:\*{0,2})?(?:product\s+)?description(?:\*{0,2})?\s*[:\-]?\s*",
                    "",
                    original,
                    count=1,
                    flags=re.IGNORECASE,
                ).strip()

                if cleaned != original.strip():
                    if cleaned:
                        node.replace_with(cleaned)
                    else:
                        node.extract()

                # Only the beginning of the description should be modified.
                break

            if soup.body:
                return "".join(
                    str(item)
                    for item in soup.body.contents
                ).strip()

            return "".join(
                str(item)
                for item in soup.contents
            ).strip()

        except Exception:
            # If HTML parsing fails, continue with plain-text cleaning.
            pass

    # ----------------------------------------------------------
    # Plain-text description
    # ----------------------------------------------------------
    value = re.sub(
        r"^\s*(?:\*{0,2})?(?:product\s+)?description(?:\*{0,2})?\s*[:\-]?\s*",
        "",
        value,
        count=1,
        flags=re.IGNORECASE,
    ).strip()

    return value


def _format_ai_description(
    title: str,
    ai_desc: str,
    fallback: str
) -> str:

    # Clean both paths.
    # In your current non-AI use, `fallback` is the source description.
    fallback = _clean_description_content(fallback)
    ai_desc = _clean_description_content(ai_desc)

    # No AI description: use cleaned scraped source description.
    if not ai_desc:
        return fallback or f"<h2>{html.escape(title, quote=False)}</h2>"

    paragraphs = [
        p.strip()
        for p in re.split(r"\n\s*\n", ai_desc)
        if p.strip()
    ]

    if not paragraphs:
        paragraphs = [ai_desc.strip()]

    body = "".join(
        f"<p>{p}</p>"
        for p in paragraphs
    )

    return f"<h2>{html.escape(title, quote=False)}</h2>{body}"


def _scrape_wordpress_source(
    product_url: str,
    log=None
) -> dict:

    low = product_url.lower()

    # ==========================================================
    # WILSON JACKETS
    # ==========================================================
    if "wilsonjackets.com" in low:
        _emit(log, "🧩 Wilson: one Selenium pass for product + images")
        return scrape_wilsonjackets_product(product_url)

    # ==========================================================
    # VANSON JACKETS
    # ==========================================================
    if "vansonjackets.com" in low:
        _emit(log, "🧩 Vanson: requests scraper")
        return scrape_vanson_product(product_url)

    # ==========================================================
    # FAST WORDPRESS / WOOCOMMERCE SCRAPER
    # ==========================================================
    _emit(log, "📡 Fast WordPress/WooCommerce scraper...")
    data = {}
    try:
        data = scrape_wordpress_product(product_url) or {}
    except Exception as exc:
        _emit(log, f"⚠️ WordPress scraper failed: {type(exc).__name__}: {exc}")

    # ==========================================================
    # GENERIC HTML FALLBACK
    # ==========================================================
    if (
        not data.get("title")
        or not data.get("spec_text")
    ):
        _emit(log, "🔄 Generic HTML fallback...")
        try:
            generic = scrape_product(product_url) or {}
            data = _merge(data, generic)
        except Exception as exc:
            _emit(log, f"⚠️ Generic HTML fallback failed: {type(exc).__name__}: {exc}")

    # ==========================================================
    # FULL SELENIUM PRODUCT FALLBACK
    # Important: recover title/price/specs/images, not images only.
    # ==========================================================
    if (
        not data.get("title")
        or not data.get("spec_text")
        or not data.get("images")
    ):
        _emit(log, "🧭 Last resort: FULL Selenium product fallback...")
        selenium_data, selenium_logs = scrape_product_full(product_url, debug=True)
        data = _merge(data, selenium_data or {})
        for message in selenium_logs[-7:]:
            _emit(log, message)

    # ==========================================================
    # SOURCE-SPECIFIC IMAGE FALLBACKS
    # ==========================================================
    images = list(data.get("images") or [])

    if not images and "shoplectic.com" in low:
        _emit(log, "🧩 Shoplectic Selenium image fallback...")
        images = scrape_shoplectic_images(product_url)

    elif not images and "danezon.com" in low:
        _emit(log, "🧩 Danezon Selenium image fallback...")
        images = scrape_danezon_images(product_url)

    if not images:
        images = _simple_image_fallback(data.get("canonical_url") or product_url)
        if images:
            _emit(log, f"✅ Static HTML images: {len(images)}")

    # Compatibility image-only Selenium fallback, only if all full-data paths
    # still returned no images.
    if not images:
        images, image_logs = scrape_product_images(product_url, debug=True)
        for message in image_logs[-4:]:
            _emit(log, message)

    data["images"] = images
    return data


def prepare_product(
    product_url: str,
    source_type: str,
    log=None
) -> PreparedProduct:

    _emit(
        log,
        "🔍 Preparing source product ONCE..."
    )

    # ==========================================================
    # SCRAPE SOURCE
    # ==========================================================
    if source_type.strip().lower() == "shopify":

        _emit(
            log,
            "🛍️ Shopify JSON scraper..."
        )

        data = scrape_shopify_product(
            product_url
        )

    else:

        data = _scrape_wordpress_source(
            product_url,
            log=log
        )

    # ==========================================================
    # TITLE
    # IMPORTANT: title scraping is NEVER allowed to block upload.
    # ==========================================================
    title = (data.get("title") or "").strip()

    if not title:
        title = _title_from_url(data.get("canonical_url") or product_url)
        _emit(log, f"🛟 Title fallback from URL: {title}")

    # ==========================================================
    # SPECIFICATIONS
    # ==========================================================
    raw_spec_text = _extract_spec_text(
        data
    )

    title = _clean_product_text(title)
    spec_text = _normalize_specs_order(
        raw_spec_text, title=title
    )

    # Source price is ignored. Final price comes from Material.
    price, detected_material = _price_from_material(spec_text)
    _emit(log, f"💰 Fixed material price: {detected_material} → {price}")

    short_description = _build_short_description(
        spec_text
    )

    _emit(
        log,
        "📋 Specifications normalized"
    )

    # ==========================================================
    # IMAGE URLS
    # ==========================================================
    image_urls = []

    for image in data.get("images") or []:

        if (
            image
            and image not in image_urls
        ):
            image_urls.append(
                image
            )

        if len(image_urls) >= 120:  # bounded candidate pool before visual deduplication
            break

    _emit(
        log,
        f"🎯 Source images selected: {len(image_urls)}"
    )

    first_image = (
        image_urls[0]
        if image_urls
        else None
    )

    # ==========================================================
    # AI - RUN ONCE
    # ==========================================================
    _emit(
        log,
        "✍️ AI description + meta + gender (one call)..."
    )

    ai_desc, ai_meta, ai_gender = generate_content(
        title,
        spec_text,
        first_image
    )

    # ==========================================================
    # GENDER
    # Priority: real WooCommerce variation form -> strong title words -> AI.
    # ==========================================================
    source_gender = data.get("gender_hint")
    if source_gender in ("Men", "Women", "Unisex"):
        gender = source_gender
    else:
        text_gender = _infer_gender_from_text(title, spec_text)
        if text_gender in ("Men", "Women"):
            gender = text_gender
        elif ai_gender in ("Men", "Women", "Unisex"):
            gender = ai_gender
        else:
            gender = "Unisex"

    if gender not in ("Men", "Women"):
        gender = "Unisex"

    _emit(
        log,
        f"👕 Gender: {gender}"
    )

    # ==========================================================
    # DESCRIPTION
    # ==========================================================
    description = _format_ai_description(
        title,
        ai_desc or "",
        data.get("desc") or ""
    )

    meta_description = (
        ai_meta or ""
    )

    # ==========================================================
    # PREPARE IMAGES ONCE
    # ==========================================================
    _emit(
        log,
        "🖼️ Downloading/resizing images ONCE..."
    )

    prepared_images = prepare_images(
        image_urls,
        log=log
    )

    _emit(
        log,
        f"⚡ Prepared image files: {len(prepared_images)}"
    )

    # ==========================================================
    # FINAL PREPARED PRODUCT
    # ==========================================================
    return PreparedProduct(
        source_url=product_url,
        source_type=source_type,
        title=title,
        price=price,
        description=description,
        short_description=short_description,
        spec_text=spec_text,
        meta_description=meta_description,
        gender=gender,
        image_urls=image_urls,
        prepared_images=prepared_images,
    )
