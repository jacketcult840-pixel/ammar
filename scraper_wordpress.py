from __future__ import annotations

import html as html_lib
import json
import re
from urllib.parse import urljoin, urlparse, urlunparse

from bs4 import BeautifulSoup

from http_client import make_session, TIMEOUT

SPEC_LABELS = [
    "Material", "Inner", "Internal", "Internal Lining", "Interior", "Interior Lining",
    "Front", "Closure", "Collar", "Style", "Pocket", "Pockets",
    "Sleeve", "Sleeves", "Cuff", "Cuffs", "Color", "Colour"
]


def clean_text(txt):
    return re.sub(r"\s+", " ", txt or "").strip()


def clean_image_url(src):
    if not src:
        return ""
    src = html_lib.unescape(str(src)).strip()
    if src.startswith("//"):
        src = "https:" + src
    src = src.split("?")[0]
    src = re.sub(r"-\d+x\d+(?=\.)", "", src)
    return src.strip()


def _money_from_text(text: str) -> str:
    text = clean_text(text).replace(",", "")
    m = re.search(r"(?:US\$|USD|\$|£|€)?\s*(\d+(?:\.\d{1,2})?)", text)
    return m.group(1) if m else "0"


def _first_product_jsonld(soup: BeautifulSoup) -> dict:
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw = script.string or script.get_text() or ""
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except Exception:
            continue

        stack = obj if isinstance(obj, list) else [obj]
        while stack:
            item = stack.pop(0)
            if isinstance(item, list):
                stack.extend(item)
                continue
            if not isinstance(item, dict):
                continue
            if item.get("@type") == "Product":
                return item
            graph = item.get("@graph")
            if isinstance(graph, list):
                stack.extend(graph)
    return {}


def _parse_variations(form) -> list[dict]:
    if not form:
        return []
    raw = form.get("data-product_variations") or ""
    if not raw or raw == "false":
        return []
    try:
        return json.loads(html_lib.unescape(raw))
    except Exception:
        return []


def _variation_gender_hint(form, variations: list[dict]) -> str | None:
    if not form:
        return None

    def normalize_name(value: str) -> str:
        value = clean_text(value or "").lower()

        # WooCommerce prefixes remove
        value = value.replace("attribute_", "")
        value = value.replace("pa_", "")

        # _, - ko spaces mein normalize
        value = re.sub(r"[_\-]+", " ", value)
        value = re.sub(r"\s+", " ", value).strip()

        return value

    attribute_names = set()
    options_by_name = {}

    # ==========================================================
    # 1. ACTUAL SELECT FIELDS
    # ==========================================================
    for select in form.select("select"):
        raw_name = (
            select.get("name")
            or select.get("id")
            or ""
        )

        name = normalize_name(raw_name)

        if name:
            attribute_names.add(name)

        options = set()

        for option in select.find_all("option"):
            option_text = clean_text(
                option.get_text(" ", strip=True)
            ).lower().strip()

            option_value = (
                option.get("value") or ""
            ).lower().strip()

            if option_text:
                options.add(option_text)

            if option_value:
                options.add(option_value)

        options_by_name[name] = options

    # ==========================================================
    # 2. LABELS
    # ==========================================================
    for label in form.select("label"):
        label_text = normalize_name(
            label.get_text(" ", strip=True)
        )

        if label_text:
            attribute_names.add(label_text)

    # ==========================================================
    # 3. VARIATION JSON ATTRIBUTE KEYS
    # ==========================================================
    for variation in variations:
        attrs = variation.get("attributes") or {}

        for key in attrs.keys():
            normalized = normalize_name(str(key))

            if normalized:
                attribute_names.add(normalized)

    # ==========================================================
    # 4. SIZE ATTRIBUTE DETECTION
    # IMPORTANT:
    # Women/Men Size has HIGHER priority than Gender selector.
    # ==========================================================

    women_size_names = {
        "women size",
        "women sizes",
        "womens size",
        "womens sizes",
        "women's size",
        "women's sizes",
    }

    men_size_names = {
        "men size",
        "men sizes",
        "mens size",
        "mens sizes",
        "men's size",
        "men's sizes",
    }

    has_women_size = any(
        name in women_size_names
        for name in attribute_names
    )

    has_men_size = any(
        name in men_size_names
        for name in attribute_names
    )

    # Women-specific product
    if has_women_size and not has_men_size:
        return "Women"

    # Men-specific product
    if has_men_size and not has_women_size:
        return "Men"

    # Both Men + Women size attributes
    if has_women_size and has_men_size:
        return "Unisex"

    # ==========================================================
    # 5. GENDER SELECTOR
    # Only check this if no Men/Women-specific size was found.
    # ==========================================================

    for name, options in options_by_name.items():

        if name == "gender" or "gender" in name.split():

            # IMPORTANT:
            # exact option comparison.
            # "male" must NOT match inside "female".
            has_male = "male" in options
            has_female = "female" in options

            if has_male and has_female:
                return "Unisex"

            if has_female and not has_male:
                return "Women"

            if has_male and not has_female:
                return "Men"

    return None


def _extract_price(soup: BeautifulSoup, product_jsonld: dict, variations: list[dict]) -> str:
    # 1) Current/sale price from visible WooCommerce product summary.
    selectors = [
        "div.summary p.price ins bdi",
        "div.summary p.price ins .woocommerce-Price-amount",
        "p.price ins bdi",
        "p.price ins .woocommerce-Price-amount",
        "div.summary p.price bdi",
        "p.price bdi",
        "meta[itemprop='price']",
        "[itemprop='price']",
    ]
    for sel in selectors:
        tag = soup.select_one(sel)
        if not tag:
            continue
        raw = tag.get("content") if tag.name == "meta" else tag.get_text(" ", strip=True)
        p = _money_from_text(raw or "")
        if p != "0":
            return p

    # 2) WooCommerce variation JSON is extremely reliable on variable products.
    vals = []
    for variation in variations:
        for key in ("display_price", "display_regular_price"):
            value = variation.get(key)
            try:
                value = float(value)
            except Exception:
                continue
            if value > 0:
                vals.append(value)
                break
    if vals:
        v = min(vals)
        return f"{v:.2f}".rstrip("0").rstrip(".")

    # 3) JSON-LD Product offers.
    offers = product_jsonld.get("offers") if isinstance(product_jsonld, dict) else None
    offer_items = offers if isinstance(offers, list) else [offers] if isinstance(offers, dict) else []
    candidates = []
    for offer in offer_items:
        for key in ("price", "lowPrice", "highPrice"):
            value = offer.get(key)
            try:
                fv = float(str(value).replace(",", ""))
            except Exception:
                continue
            if fv > 0:
                candidates.append(fv)
    if candidates:
        v = min(candidates)
        return f"{v:.2f}".rstrip("0").rstrip(".")

    # 4) Last text fallback scoped to common price containers.
    for sel in ("div.summary .price", ".summary .price", ".product-summary .price"):
        tag = soup.select_one(sel)
        if tag:
            nums = re.findall(r"\d+(?:\.\d{1,2})?", tag.get_text(" ", strip=True).replace(",", ""))
            vals = [float(x) for x in nums if float(x) > 0]
            if vals:
                v = min(vals)
                return f"{v:.2f}".rstrip("0").rstrip(".")

    return "0"


def _extract_specs(soup: BeautifulSoup, product_jsonld: dict) -> list[str]:
    specs = []

    # Primary source: WooCommerce short description, independent of long description tab.
    for container_sel in (
        ".woocommerce-product-details__short-description",
        ".short-description",
        ".product-short-description",
    ):
        container = soup.select_one(container_sel)
        if not container:
            continue
        items = container.select("li")
        if items:
            for li in items:
                txt = clean_text(li.get_text(" ", strip=True))
                if ":" in txt or " - " in txt:
                    specs.append(txt)
            if specs:
                return specs

    # Product JSON-LD description is a good fallback on sites such as PrimeJackets.
    raw_sources = []
    if isinstance(product_jsonld, dict):
        raw_sources.append(str(product_jsonld.get("description") or ""))
    raw_sources.append(soup.get_text("\n", strip=True))

    seen = set()
    for raw in raw_sources:
        for label in SPEC_LABELS:
            # Stop at the next known label when JSON-LD concatenates specs without line breaks.
            next_labels = "|".join(re.escape(x) for x in SPEC_LABELS)
            m = re.search(
                rf"(?:^|\n|\b){re.escape(label)}\s*[:\-]\s*(.+?)(?=(?:{next_labels})\s*[:\-]|\n|$)",
                raw,
                re.I | re.S,
            )
            if not m:
                continue
            value = clean_text(m.group(1))
            if not value:
                continue
            item = f"{label}: {value}"
            key = item.lower()
            if key not in seen:
                seen.add(key)
                specs.append(item)
        if specs:
            break

    return specs


def _extract_images(soup: BeautifulSoup, product_jsonld: dict, variations: list[dict], base_url: str) -> list[str]:
    from gallery_images import gallery
    return gallery(soup, base_url, product_jsonld)


def parse_wordpress_html(html: str, base_url: str = "") -> dict:
    soup = BeautifulSoup(html or "", "lxml")
    product_jsonld = _first_product_jsonld(soup)
    form = soup.select_one("form.variations_form")
    variations = _parse_variations(form)

    # ---------------- TITLE ----------------
    title = ""
    for sel in (
        "h1.product_title",
        "h1.product-title",
        "h1.entry-title",
        ".summary h1",
        "main h1",
        "h1[itemprop='name']",
    ):
        tag = soup.select_one(sel)
        if tag:
            title = clean_text(tag.get_text(" ", strip=True))
            if title:
                break

    if not title:
        og = soup.select_one("meta[property='og:title']")
        if og:
            title = clean_text(og.get("content"))
    if not title and isinstance(product_jsonld, dict):
        title = clean_text(product_jsonld.get("name"))
    if not title and soup.title:
        title = clean_text(soup.title.get_text(" ", strip=True))
        title = re.sub(r"\s*[|\-]\s*(Shop Now|Prime Jackets|[^|\-]{0,30})$", "", title, flags=re.I).strip()

    price = _extract_price(soup, product_jsonld, variations)
    specs = _extract_specs(soup, product_jsonld)
    spec_text = "\n".join(specs)

    short_desc = (
        "<strong>Product Specifications:</strong><br><br>" + spec_text.replace("\n", "<br>")
        if spec_text else ""
    )

    # Preserve the old behavior of using a product-specific H2 as description fallback.
    # IMPORTANT:
    # Remove unwanted leading "Description" / "Product Description" text
    # while preserving the actual product-specific heading.
    desc_html = ""
    desc_box = soup.select_one("div#tab-description, div.woocommerce-Tabs-panel--description")

    if desc_box:
        for h2 in desc_box.find_all("h2"):
            txt = clean_text(
                h2.get_text(" ", strip=True)
            )

            # Examples:
            # "Description Dream To You Baek Sung-chul Jacket"
            # -> "Dream To You Baek Sung-chul Jacket"
            #
            # "Product Description: Dream To You..."
            # -> "Dream To You..."
            txt = re.sub(
                r"^\s*(?:product\s+)?description\s*[:\-]?\s*",
                "",
                txt,
                count=1,
                flags=re.IGNORECASE,
            ).strip()

            if txt:
                desc_html = f"<h2>{txt}</h2>"
                break

    if not desc_html and title:
        desc_html = f"<h2>{title}</h2>"

    images = _extract_images(soup, product_jsonld, variations, base_url)
    gender_hint = _variation_gender_hint(form, variations)

    canonical = ""
    c = soup.select_one("link[rel='canonical']")
    if c:
        canonical = urljoin(base_url, c.get("href") or "")

    return {
        "title": title,
        "price": price,
        "desc": desc_html,
        "short_desc": short_desc,
        "spec_text": spec_text,
        "images": images,
        "gender_hint": gender_hint,
        "canonical_url": canonical,
    }


def _merge(primary: dict, fallback: dict) -> dict:
    out = dict(primary or {})
    for key in ("title", "price", "desc", "short_desc", "spec_text", "gender_hint", "canonical_url"):
        cur = out.get(key)
        if (not cur or cur == "0") and fallback.get(key):
            out[key] = fallback[key]
    if not out.get("images") and fallback.get("images"):
        out["images"] = list(fallback["images"])
    return out


def _slug_from_url(url: str) -> str:
    path = urlparse(url).path.rstrip("/")
    return path.split("/")[-1] if path else ""


def _title_from_url(url: str) -> str:
    try:
        path = urlparse(url).path.rstrip("/")
        slug = path.split("/")[-1] if path else ""
    except Exception:
        slug = ""
    slug = re.sub(r"[-_]+", " ", slug)
    slug = clean_text(slug)
    return " ".join(w[:1].upper() + w[1:] for w in slug.split()) if slug else ""


def _root_product_candidate(url: str) -> str | None:
    parsed = urlparse(url)
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0].lower() == "product":
        new_path = "/" + "/".join(parts[1:])
        return urlunparse((parsed.scheme, parsed.netloc, new_path, "", "", ""))
    return None


def _parse_store_api_product(product: dict, base_url: str) -> dict:
    if not isinstance(product, dict):
        return {}

    title = clean_text(product.get("name"))
    prices = product.get("prices") or {}
    price = "0"
    raw = prices.get("price") or prices.get("sale_price") or prices.get("regular_price")
    try:
        minor = int(prices.get("currency_minor_unit", 2))
        if raw not in (None, ""):
            val = float(raw) / (10 ** minor)
            if val > 0:
                price = f"{val:.2f}".rstrip("0").rstrip(".")
    except Exception:
        pass

    images = []
    for img in product.get("images") or []:
        if isinstance(img, dict):
            src = clean_image_url(img.get("src") or img.get("thumbnail") or "")
            if src and src not in images:
                images.append(src)

    # Store API short_description usually contains the exact WooCommerce specs list.
    short_html = product.get("short_description") or ""
    soup = BeautifulSoup(short_html, "lxml")
    specs = []
    for li in soup.select("li"):
        txt = clean_text(li.get_text(" ", strip=True))
        if txt:
            specs.append(txt)
    spec_text = "\n".join(specs)
    short_desc = (
        "<strong>Product Specifications:</strong><br><br>" + spec_text.replace("\n", "<br>")
        if spec_text else ""
    )

    return {
        "title": title,
        "price": price,
        "desc": f"<h2>{title}</h2>" if title else "",
        "short_desc": short_desc,
        "spec_text": spec_text,
        "images": images,
        "gender_hint": None,
        "canonical_url": product.get("permalink") or base_url,
    }


def _store_api_fallback(session, url: str) -> dict:
    parsed = urlparse(url)
    slug = _slug_from_url(url)
    if not parsed.scheme or not parsed.netloc or not slug:
        return {}
    endpoint = f"{parsed.scheme}://{parsed.netloc}/wp-json/wc/store/v1/products"
    try:
        response = session.get(endpoint, params={"slug": slug}, timeout=TIMEOUT)
        if response.status_code != 200:
            return {}
        payload = response.json()
        if isinstance(payload, list) and payload:
            return _parse_store_api_product(payload[0], url)
    except Exception:
        return {}
    return {}


def scrape_wordpress_product(url):
    """Fast, resilient WordPress/WooCommerce scraper.

    It tries the supplied URL, a common /product/ -> root canonical candidate,
    follows canonical URLs, and finally uses the public WooCommerce Store API
    when frontend HTML is incomplete.
    """
    session = make_session()
    best = {}

    candidates = [url]
    root_candidate = _root_product_candidate(url)
    if root_candidate and root_candidate not in candidates:
        candidates.append(root_candidate)

    attempted = set()
    idx = 0
    while idx < len(candidates) and idx < 4:
        candidate = candidates[idx]
        idx += 1
        if candidate in attempted:
            continue
        attempted.add(candidate)

        try:
            response = session.get(candidate, timeout=TIMEOUT, allow_redirects=True)
            if response.status_code >= 400:
                continue
            parsed = parse_wordpress_html(response.text, response.url or candidate)
            best = _merge(best, parsed)

            final_url = response.url or candidate
            if final_url and final_url not in attempted and final_url not in candidates:
                candidates.append(final_url)
            canonical = parsed.get("canonical_url")
            if canonical and canonical not in attempted and canonical not in candidates:
                candidates.append(canonical)

            # Good enough for this tool: source price is intentionally ignored.
            if best.get("title") and best.get("spec_text") and best.get("images"):
                break
        except Exception:
            continue

    # If frontend data is incomplete, use WooCommerce's public Store API.
    if (not best.get("title")) or (not best.get("spec_text")) or (not best.get("images")):
        api = _store_api_fallback(session, best.get("canonical_url") or root_candidate or url)
        best = _merge(best, api)

    # Absolute last-resort title. Never let title failure stop the pipeline.
    if not best.get("title"):
        best["title"] = _title_from_url(best.get("canonical_url") or root_candidate or url)

    return best
