from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import re
import json
from html import unescape
from urllib.parse import unquote, urljoin, urlsplit
from threading import local
from time import monotonic
from bs4 import BeautifulSoup

import config
from http_client import make_session, TIMEOUT
from image_pipeline import PreparedImage, prepare_images, unique_photos
from gallery_images import photo_key as _photo_key


def validate_store(site_config: dict) -> None:
    missing = config.missing_store_credentials(site_config)
    if missing:
        raise ValueError("Missing target credentials: " + ", ".join(missing))


def _wc_auth(site_config: dict) -> tuple[str, str]:
    return site_config["CK"], site_config["CS"]


def _wp_auth(site_config: dict) -> tuple[str, str]:
    return site_config["WP_USER"], site_config["WP_PASS"]


def _product_api(site_config: dict) -> str:
    return f"{site_config['STORE_URL'].rstrip('/')}/wp-json/wc/v3/products"


def _is_duplicate(title: str, site_config: dict) -> bool:
    session = make_session()
    response = session.get(
        _product_api(site_config),
        params={"search": title, "per_page": 10},
        auth=_wc_auth(site_config),
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    for product in response.json():
        if product.get("name", "").strip().casefold() == title.strip().casefold():
            return True
    return False


def _next_sku(site_config: dict) -> str:
    session = make_session()
    try:
        response = session.get(
            _product_api(site_config),
            params={"per_page": 1, "orderby": "date", "order": "desc"},
            auth=_wc_auth(site_config),
            timeout=TIMEOUT,
        )
        response.raise_for_status()
        products = response.json()
        last_sku = products[0].get("sku", "") if products else ""
        if last_sku.isdigit():
            return str(int(last_sku) + 1)
        digits = re.findall(r"\d+", last_sku)
        if digits:
            old = digits[-1]
            return last_sku[: last_sku.rfind(old)] + str(int(old) + 1)
    except Exception:
        pass
    return ""


def _upload_prepared_image(image: PreparedImage, site_config: dict) -> int:
    session = make_session()
    media_api = f"{site_config['STORE_URL'].rstrip('/')}/wp-json/wp/v2/media"
    headers = {
        "Content-Disposition": f'attachment; filename="{image.filename}"',
        "Content-Type": "image/webp",
    }
    response = session.post(
        media_api,
        headers=headers,
        data=image.content,
        params={"title": image.display_name, "alt_text": image.display_name},
        auth=_wp_auth(site_config),
        timeout=TIMEOUT,
    )
    if response.status_code != 201:
        raise RuntimeError(f"media HTTP {response.status_code}: {response.text[:180]}")
    return int(response.json()["id"])


def _upload_images(images: list[PreparedImage], site_config: dict, log=None, photo_ids=None) -> list[dict]:
    if not images:
        return []

    uploaded: dict[int, dict] = {}
    workers = min(config.IMAGE_UPLOAD_WORKERS, len(images))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="image-upload") as executor:
        futures = {
            executor.submit(_upload_prepared_image, image, site_config): (i, image)
            for i, image in enumerate(images, 1)
        }
        for future in as_completed(futures):
            i, image = futures[future]
            try:
                media_id = future.result()
                if photo_ids is not None:
                    for url in (image.source_url, *getattr(image, "aliases", ())):
                        photo_ids[_photo_key(url)] = media_id
                uploaded[i] = {"id": media_id}
                if log:
                    log(f"✅ Uploaded image {i}/{len(images)} (ID {media_id})")
            except Exception as exc:
                if log:
                    log(f"⚠️ Image {i} upload failed: {exc}")
    return [uploaded[i] for i in sorted(uploaded)]


# Resolve only existing WooCommerce global attributes. Never fall back to local names.
_ALIASES = {
    "Men Size": {"mensize", "menssize", "mensizes", "menssizes", "malesize"},
    "Women Size": {"womensize", "womenssize", "womensizes", "womenssizes", "femalesize"},
    "Size": {"size", "sizes", "unisexsize", "unisexsizes"},
    "Gender": {"gender", "genders"},
    "Color": {"color", "colors", "colour", "colours"},
}


def _attribute_rows(session, store, suffix):
    url = _product_api(store) + "/attributes" + suffix
    result = []
    seen = set()
    for page in range(1, 101):
        response = session.get(url, params={"per_page": 100, "page": page, "hide_empty": "false"},
                               auth=_wc_auth(store), timeout=TIMEOUT, allow_redirects=False)
        if response.status_code != 200:
            raise RuntimeError(f"Global attributes{suffix} HTTP {response.status_code}. Check store URL and API access.")
        try:
            data = response.json()
        except ValueError as exc:
            raise RuntimeError("Store returned non-JSON instead of global attributes or terms.") from exc
        if not isinstance(data, list):
            raise RuntimeError("Invalid WooCommerce attribute list.")
        for row in data:
            if (not isinstance(row, dict) or not isinstance(row.get("id"), int)
                    or row["id"] <= 0 or row["id"] in seen
                    or not isinstance(row.get("name"), str) or not row["name"].strip()):
                raise RuntimeError("Incomplete or repeated WooCommerce attribute/term data.")
            seen.add(row["id"])
            result.append(row)
        pages = response.headers.get("X-WP-TotalPages")
        if (pages and page >= int(pages)) or (not pages and len(data) < 100):
            return result
    raise RuntimeError("Global attribute pagination did not finish.")


def _resolve_global(rows, label):
    matches = []
    for row in rows:
        slug = re.sub(r"^pa[_-]", "", str(row.get("slug", "")).lower())
        keys = {re.sub("[^a-z0-9]", "", s.casefold()) for s in (row["name"], slug)}
        if keys & _ALIASES[label]:
            matches.append(row)
    if len(matches) != 1:
        available = ", ".join(a["name"] for a in rows) or "none"
        raise RuntimeError(f"Expected one global '{label}', found {len(matches)}. Products > Attributes: {available}")
    return matches[0]


def _color_key(value):
    value = unquote(unescape(str(value or ""))).casefold()
    return re.sub(r"[\s_-]+", " ", value.replace("grey", "gray")).strip()


def _is_color(value):
    return re.sub(r"^(attribute )?(pa )?", "", _color_key(value)) in {
        "colour", "color", "colors", "colours", "choose color", "choose colour",
        "select color", "select colour", "jacket color", "jacket colour"
    }


def _woo_colors(soup):
    form = soup.select_one("form.variations_form")
    if form is None:
        return {}
    raw = form.get("data-product_variations") or "[]"
    variations = json.loads(raw) or []
    selects = [s for s in form.select("select") if
               _is_color(s.get("name")) or _is_color(s.get("data-attribute_name"))]
    if len(selects) > 1:
        raise ValueError("Multiple color selectors. Review this product.")
    labels, colors = {}, {}
    if selects:
        for opt in selects[0].select("option[value]"):
            value = opt["value"].strip()
            if value and not opt.has_attr("disabled"):
                label = opt.get_text(" ", strip=True) or value
                labels[_color_key(value)] = label
                colors[label] = ""
    for row in variations:
        for key, value in (row.get("attributes") or {}).items():
            if not value or not _is_color(key):
                continue
            label = labels.get(_color_key(value), value)
            if labels and label not in colors:
                continue
            img = row.get("image") or {}
            if not colors.get(label):
                colors[label] = img.get("full_src") or img.get("src") or ""
    if selects and not colors:
        raise ValueError("Color selector has no readable options.")
    return colors


def _shopify_colors(data):
    colors = {}
    for i, option in enumerate(data.get("options") or []):
        name = option.get("name") if isinstance(option, dict) else option
        if not _is_color(name):
            continue
        if colors:
            raise ValueError("Multiple Shopify color selectors.")
        if isinstance(option, dict):
            colors.update({v: "" for v in option.get("values", []) if v})
        for row in data.get("variants", []):
            values = row.get("options") or []
            value = row.get(f"option{i+1}") or (values[i] if i < len(values) else None)
            if value and not colors.get(value):
                image = row.get("featured_image") or {}
                colors[value] = image.get("src", "") if isinstance(image, dict) else str(image)
        if not colors:
            raise ValueError("No readable Shopify color options.")
    return colors


# The original PreparedProduct drops source variation data. Keep only the last
# product's public color mapping on this upload thread, never store credentials.
_last = local()


def _source_colors(prepared, log):
    url = prepared.source_url
    shopify = prepared.source_type.strip().lower() == "shopify"
    key = (url, shopify, id(prepared))
    if getattr(_last, "key", None) == key and monotonic() - _last.time < 180:
        return _last.colors.copy()
    if shopify:
        url = url.split("?")[0].split("#")[0].rstrip("/")
        if not url.endswith(".js"):
            url += ".js"
    with make_session() as session:
        response = session.get(url, timeout=TIMEOUT)
        if response.status_code != 200:
            raise RuntimeError(f"Source color check HTTP {response.status_code}. No product created.")
        if shopify:
            colors = _shopify_colors(response.json())
        else:
            soup = BeautifulSoup(response.content, "html.parser")
            if not soup.select_one("form.variations_form, h1.product_title, div.product, [itemtype$='/Product'], .woocommerce-product-gallery"):
                raise RuntimeError("Cannot verify source product for colors. Check blocked or dynamic page.")
            colors = _woo_colors(soup)
    if not colors and log:
        log("No readable color variation found. Using standard size / gender variations.")
    _last.colors, _last.time, _last.key = colors.copy(), monotonic(), key
    return colors


def _match_colors(colors, terms, warn):
    result = {}
    for label, image in colors.items():
        key = _color_key(label)
        matches = [t for t in terms if key and key == _color_key(t["name"])]
        if not matches:
            matches = [t for t in terms if key and key == _color_key(t.get("slug"))]
        if len(matches) != 1 or matches[0]["name"] in result:
            warn(f"Skipped color {label} (missing, ambiguous or repeated global term)")
            continue
        result[matches[0]["name"]] = image
    return result


def _color_photos(prepared, colors, log):
    photos = list(prepared.prepared_images)
    known = {_photo_key(u) for p in photos for u in (p.source_url, *getattr(p, "aliases", ()))}
    extra = []
    for url in colors.values():
        if not url or _photo_key(url) in known:
            continue
        host = urlsplit(url).hostname
        if host in (urlsplit(prepared.source_url).hostname, "cdn.shopify.com"):
            known.add(_photo_key(url))
            extra.append(url)
    # Additional linked variation photos are separate from the gallery limit.
    for start in range(0, len(extra), max(1, config.MAX_IMAGES)):
        photos.extend(prepare_images(extra[start:start+max(1, config.MAX_IMAGES)], log=log, protect=colors.values()))
    return unique_photos(photos, colors.values())


def _attributes_for_gender(gender, store, log=None, colors=None, warn=print, selected=None):
    labels = {"Men": ["Men Size"], "Women": ["Women Size"]}.get(gender, ["Size", "Gender"])
    if colors:
        labels.append("Color")
    attributes = []
    with make_session() as session:
        rows = _attribute_rows(session, store, "")
        for position, label in enumerate(labels):
            try:
                attr = _resolve_global(rows, label)
                terms = _attribute_rows(session, store, f"/{attr['id']}/terms")
            except Exception as exc:
                if label != "Color":
                    raise
                warn(f"Global Color unavailable ({type(exc).__name__}). Skipped: " + ", ".join(colors))
                colors.clear()
                continue
            if label == "Color":
                matched = _match_colors(colors, terms, warn)
                colors.clear()
                colors.update(matched)
                if not matched:
                    warn("No matching colors. Uploaded with standard size/gender only.")
                    continue
                options = list(matched)
            else:
                options = [t["name"] for t in terms]
            if not options:
                raise RuntimeError(f"No terms for global {attr['name']}. Check Products > Attributes > Configure terms.")
            if log:
                log(f"Global {attr['name']} (ID {attr['id']}): {len(options)} options")
            if selected is not None:
                selected.append(label)
            attributes.append({"id": attr["id"], "position": position, "visible": True,
                               "variation": True, "options": options})
    return attributes


def _create_variation(product_id, attributes, price, site_config, color=None, photo_id=None, warn=print):
    api = f"{_product_api(site_config)}/{product_id}/variations"
    attrs = [{"id": attr["id"], "option": ""} for attr in attributes]

    payload = {"regular_price": price, "attributes": attrs}
    if color:
        attrs[-1]["option"] = color
    if photo_id:
        payload["image"] = {"id": photo_id}
    with make_session() as session:
        response = session.post(api, json=payload, auth=_wc_auth(site_config), timeout=TIMEOUT)
        if response.status_code not in (200, 201):
            raise RuntimeError(f"variation {color or 'Any'} HTTP {response.status_code}: {response.text[:180]}")
        saved = response.json()
        if not saved.get("id"):
            raise RuntimeError("Variation creation was not confirmed.")
        if photo_id and (saved.get("image") or {}).get("id") != photo_id:
            warn(f"Store did not confirm the image for {color}")
        if color and not any(a.get("id") == attrs[-1]["id"] and _color_key(a.get("option")) == _color_key(color)
                             for a in saved.get("attributes", [])):
            raise RuntimeError(f"Store did not confirm the selected color {color}.")


# Product title -> existing store category. Exact category names or slugs only.
_TYPES = {
    "jacket": ("jacket", "jackets"),
    "hoodie": ("hoodie", "hoodies", "hoody"),
    "shirt": ("shirt", "shirts"),
    "tracksuit": ("tracksuit", "tracksuits", "track suit", "track suits"),
    "coat": ("coat", "coats", "peacoat", "peacoats", "overcoat", "overcoats", "trench coat", "trench coats"),
    "vest": ("vest", "vests", "waistcoat", "waistcoats"),
    "blazer": ("blazer","blazers"),
    "sweatshirt": ("sweatshirt","sweatshirts","sweat shirt","sweat shirts"),
    "sweater": ("sweater","sweaters"),
    "t shirt": ("t shirt","t shirts","tshirt","tshirts"),
    "suit": ("suit","suits"),
    "jersey": ("jersey","jerseys"),
    "pant": ("pant","pants","trousers"),
}
_GROUPS = {"Men": ("men","mens","man","male","gents"),
           "Women": ("women","womens","woman","female","ladies")}
_CATALOG = local()


def _words(text):
    return re.sub("[^a-z0-9]+", " ", unescape(text or "").lower().replace("’","").replace("'","")).strip()


def _kind(title):
    words = _words(title)
    aliases = {v:k for k,values in _TYPES.items() for v in values}
    pattern = r"\b(?:" + "|".join(sorted(aliases, key=len, reverse=True)) + r")\b"
    matches = re.findall(pattern,words)
    if not matches:
        return None
    return aliases[matches[-1]]


def _store_categories(store):
    # Reuse results within a bulk run. No sharing across sites or API users.
    url = _product_api(store) + "/categories"
    key = (url,store["CK"])
    cache = getattr(_CATALOG,"data",{})
    now = monotonic()
    if key in cache and now < cache[key][0]:
        return cache[key][1]
    rows = {}
    with make_session() as session:
        for page in range(1,101):
            res = session.get(url, params={"page":page,"per_page":100,"hide_empty":"false",
                                           "_fields":"id,name,slug,parent"},
                              auth=_wc_auth(store),timeout=TIMEOUT,allow_redirects=False)
            if res.status_code != 200:
                raise RuntimeError(f"HTTP {res.status_code}")
            items = res.json()
            if not isinstance(items,list):
                raise ValueError("Invalid category list")
            for item in items:
                cid = int(item["id"])
                if cid <= 0 or cid in rows:
                    raise ValueError("Invalid or repeated category ID")
                rows[cid] = item
            pages = res.headers.get("X-WP-TotalPages")
            if (pages and page >= int(pages)) or (not pages and len(items)<100):
                break
        else:
            raise ValueError("Incomplete category list")
    cache = {k:v for k,v in cache.items() if now < v[0]}
    cache[key] = (now+180, rows)
    _CATALOG.data = cache
    return rows


def _category_ids(title, labels, store, warn):
    kind = _kind(title)
    if not kind:
        warn("Category skipped: product type unclear.")
        return []
    groups = [g for g in _GROUPS if g + " Size" in labels]
    if "Size" in labels and "Gender" in labels:
        groups = ["Men","Women"]
    if not groups:
        warn("Category skipped: size/gender unclear.")
        return []
    rows = _store_categories(store)
    def names(row):
        return {_words(row.get("name")), _words(row.get("slug"))}
    found = []
    for group in groups:
        gender = set(_GROUPS[group])
        types = set(_TYPES[kind])
        direct = {g+" "+t for g in gender for t in types}
        matches = set()
        for cid,row in rows.items():
            own = names(row)
            parents = names(rows.get(int(row.get("parent") or 0),{}))
            if (own & direct or (own & types and parents & gender)
                    or (own & gender and parents & types)):
                matches.add(cid)
        if len(matches)==1:
            cid = matches.pop()
            if cid not in found:
                found.append(cid)
        else:
            warn(f"Category skipped: {group} {kind} ({len(matches)} matches).")
    return [{"id":cid} for cid in found]


def upload_product(prepared, site_config: dict, log=None) -> str:
    validate_store(site_config)

    if log:
        log("🔎 Checking duplicate title...")
    if _is_duplicate(prepared.title, site_config):
        raise RuntimeError(f"SKIPPED: '{prepared.title}' already exists")

    # The original Streamlit UI keeps only the last four messages.
    notices = []
    def warn(message):
        if message not in notices:
            notices.append(message)

    try:
        colors = _source_colors(prepared, log)
    except Exception as exc:
        colors = {}
        warn(f"Source colors could not be read ({type(exc).__name__}). Using standard size/gender only.")
    selected = []
    attributes = _attributes_for_gender(prepared.gender, site_config, log, colors, warn, selected)
    for label, img in list(colors.items()):
        try:
            url = urljoin(prepared.source_url, img) if img else ""
            _photo_key(url)
            colors[label] = url
        except (TypeError, ValueError, AttributeError):
            colors[label] = ""
    if len(colors) > 60:
        warn("Too many colors (over 60). Using standard size/gender only.")
        attributes.pop()
        colors.clear()
    if colors and log:
        log("Color variations: " + ", ".join(colors))
    sku = _next_sku(site_config)

    photos = prepared.prepared_images
    if colors:
        try:
            photos = _color_photos(prepared, colors, log)
        except Exception:
            warn("Extra color photos unavailable. Using prepared gallery photos.")
    if log:
        log(f"Uploading {len(photos)} prepared images...")
    photo_ids = {}
    _upload_images(photos, site_config, log=log, photo_ids=photo_ids)
    # Extra color media belongs to the variation, not the parent gallery.
    gallery_ids = dict.fromkeys(photo_ids.get(_photo_key(img.source_url))
                                for img in prepared.prepared_images)
    uploaded_images = [{"id": media_id} for media_id in gallery_ids if media_id]
    if log:
        log(f"Gallery: {len(uploaded_images)} photos. Total unique media: {len(set(photo_ids.values()))}.")
    color_images = {label: photo_ids.get(_photo_key(url)) if url else None
                    for label, url in colors.items()}
    missing = [name for name, photo in color_images.items() if not photo]
    if missing:
        warn("No variation image attached for: " + ", ".join(missing))

    payload = {
        "name": prepared.title,
        "type": "variable",
        "status": "draft" if colors else "publish",
        "sku": sku,
        "description": prepared.description,
        "short_description": prepared.short_description,
        "images": uploaded_images,
        "attributes": attributes,
        "meta_data": [
            {"key": "_yoast_wpseo_title", "value": prepared.title},
            {"key": "_yoast_wpseo_focuskw", "value": prepared.title},
            {"key": "_yoast_wpseo_metadesc", "value": prepared.meta_description},
        ],
    }

    try:
        categories = _category_ids(prepared.title, selected, site_config, warn)
        if categories:
            payload["categories"] = categories
            if log:
                log("Category IDs: " + ", ".join(str(c["id"]) for c in categories))
    except Exception as exc:
        reason = str(exc) if re.fullmatch(r"HTTP [0-9]{3}",str(exc)) else type(exc).__name__
        warn(f"Category lookup skipped ({reason}).")

    session = make_session()
    response = session.post(
        _product_api(site_config),
        json=payload,
        auth=_wc_auth(site_config),
        timeout=TIMEOUT,
    )
    if response.status_code not in (200, 201):
        raise RuntimeError(f"product HTTP {response.status_code}: {response.text[:300]}")

    try:
        product = response.json()
    except Exception as exc:
        raise RuntimeError(f"invalid WooCommerce JSON: {response.text[:200]}") from exc

    if "id" not in product:
        raise RuntimeError(f"WooCommerce response has no product id: {product}")

    clean_price = prepared.price
    try:
        clean_price = str(int(round(float(prepared.price))))
    except Exception:
        pass

    try:
        if colors:
            for label, photo in color_images.items():
                _create_variation(product["id"], attributes, clean_price, site_config, label, photo, warn)
            result = session.put(f"{_product_api(site_config)}/{product['id']}",
                                 json={"status": "publish"}, auth=_wc_auth(site_config), timeout=TIMEOUT)
            if result.status_code != 200 or result.json().get("status") != "publish":
                raise RuntimeError(f"Publish not confirmed (HTTP {result.status_code}).")
            product = result.json()
        else:
            _create_variation(product["id"], attributes, clean_price, site_config)
    except Exception as exc:
        raise RuntimeError(f"Product #{product['id']} created. Check its status and variations before retrying. {exc}") from exc
    finally:
        if notices:
            (log or print)("⚠️ " + " | ".join(notices))
    return product.get("permalink") or f"{site_config['STORE_URL']}/?p={product['id']}"
