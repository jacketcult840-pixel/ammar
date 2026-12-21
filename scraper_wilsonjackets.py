from __future__ import annotations

import base64
import re
import time
from urllib.parse import urljoin, urlsplit, quote, unquote

import requests
from bs4 import BeautifulSoup
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from browser_utils import create_driver


SPEC_LABELS = [
    "Material",
    "Inner",
    "Front",
    "Closure",
    "Collar",
    "Style",
    "Pockets",
    "Sleeves",
    "Cuffs",
    "Color",
    "Gender",
]


def _clean_text(value: str) -> str:
    return re.sub(
        r"\s+",
        " ",
        value or "",
    ).strip()


def _normal_url(value: str, page_url: str) -> str:
    if not value:
        return ""

    value = value.strip()

    if value.startswith("data:image/"):
        return value

    value = urljoin(page_url, value)

    # IMPORTANT:
    # Keep Wilson's exact image URL.
    # Do NOT strip -510x680 / other generated size suffixes because
    # Wilson can protect/block the guessed original file.
    return value.split("#")[0].strip()


def _static_page(url: str) -> BeautifulSoup | None:
    """
    Fast/non-Selenium fallback for Wilson product text and gallery markup.
    """
    try:
        r = requests.get(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/152.0.0.0 Safari/537.36"
                ),
                "Accept": (
                    "text/html,application/xhtml+xml,application/xml;q=0.9,"
                    "image/avif,image/webp,*/*;q=0.8"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            },
            timeout=25,
            allow_redirects=True,
        )

        if r.status_code == 200 and r.text:
            return BeautifulSoup(
                r.text,
                "lxml",
            )
    except Exception:
        pass

    return None


def _title_from_soup(soup: BeautifulSoup | None) -> str:
    if not soup:
        return ""

    for selector in (
        "h1.product-title",
        "h1.product_title",
        "h1.entry-title",
        "main h1",
        "h1",
    ):
        tag = soup.select_one(selector)

        if tag:
            text = _clean_text(
                tag.get_text(
                    " ",
                    strip=True,
                )
            )

            if text:
                return text

    og = soup.select_one(
        'meta[property="og:title"]'
    )

    if og and og.get("content"):
        text = _clean_text(
            og.get("content")
        )

        if text:
            return text.split("|")[0].strip()

    return ""


def _specs_from_soup(
    soup: BeautifulSoup | None
) -> tuple[str, str]:

    if not soup:
        return "", ""

    specs = []
    front_added = False

    # Prefer actual product-specification lists.
    containers = soup.select(
        ".product-short-description, "
        ".woocommerce-product-details__short-description, "
        ".product-specifications, "
        ".short-description, "
        "#tab-description"
    )

    search_nodes = []

    for container in containers:
        search_nodes.extend(
            container.find_all(["li", "p"])
        )

    if not search_nodes:
        search_nodes = soup.find_all(
            ["li", "p"]
        )

    for node in search_nodes:
        text = _clean_text(
            node.get_text(
                " ",
                strip=True,
            )
        )

        if ":" not in text:
            continue

        key, value = text.split(
            ":",
            1,
        )

        key_low = key.strip().lower()
        value = value.strip()

        if not value:
            continue

        canonical = None

        if key_low == "material":
            canonical = "Material"
        elif key_low in ("inner", "lining"):
            canonical = "Inner"
        elif key_low in ("front", "closure"):
            canonical = "Front"

            if front_added:
                continue

            front_added = True
        elif key_low == "collar":
            canonical = "Collar"
        elif key_low in ("pocket", "pockets"):
            canonical = "Pockets"
        elif key_low in ("sleeve", "sleeves"):
            canonical = "Sleeves"
        elif key_low in ("cuff", "cuffs"):
            canonical = "Cuffs"
        elif key_low in ("color", "colour"):
            canonical = "Color"
        elif key_low == "gender":
            canonical = "Gender"

        if not canonical:
            continue

        line = f"{canonical}: {value}"

        if line not in specs:
            specs.append(line)

    spec_text = "\n".join(specs)

    short_desc = (
        "<strong>Product Specifications:</strong><br><br>"
        + spec_text.replace(
            "\n",
            "<br>",
        )
        if spec_text
        else ""
    )

    return spec_text, short_desc


def _description_from_soup(
    soup: BeautifulSoup | None,
    title: str
) -> str:

    if soup:
        desc_box = soup.select_one(
            "#tab-description, "
            ".woocommerce-Tabs-panel--description"
        )

        if desc_box:
            for h2 in desc_box.find_all("h2"):
                text = _clean_text(
                    h2.get_text(
                        " ",
                        strip=True,
                    )
                )

                text = re.sub(
                    r"^\s*(?:product\s+)?description\s*[:\-]?\s*",
                    "",
                    text,
                    flags=re.I,
                ).strip()

                if text:
                    return f"<h2>{text}</h2>"

    return (
        f"<h2>{title}</h2>"
        if title
        else ""
    )


def _gallery_urls_from_soup(
    soup: BeautifulSoup | None,
    page_url: str
) -> list[str]:

    if not soup:
        return []

    from gallery_images import gallery
    return gallery(soup, page_url)


def _source_filename(source_url: str) -> str:
    if not source_url:
        return ""

    try:
        name = urlsplit(source_url).path.rsplit("/", 1)[-1].strip()
    except Exception:
        name = ""

    return name


def _attach_filename_to_data_url(
    data_url: str,
    source_url: str
) -> str:
    """
    Add original source filename into the data URL metadata so image_pipeline.py
    can preserve it after the browser-captured image is converted to WebP.
    """
    if not data_url.startswith("data:image/"):
        return data_url

    filename = _source_filename(source_url)

    if not filename:
        return data_url

    header, encoded = data_url.split(",", 1)

    # Avoid adding the metadata twice.
    if re.search(r"(?:^|;)(?:filename|name)=", header, flags=re.I):
        return data_url

    safe_name = quote(filename, safe="._-")

    if ";base64" in header.lower():
        pos = header.lower().rfind(";base64")
        header = (
            header[:pos]
            + f";filename={safe_name}"
            + header[pos:]
        )
    else:
        header = header + f";filename={safe_name}"

    return header + "," + encoded


def _data_url_from_bytes(
    raw: bytes,
    content_type: str = "image/png",
    source_url: str = ""
) -> str:

    encoded = base64.b64encode(
        raw
    ).decode("ascii")

    data_url = (
        f"data:{content_type};base64,"
        + encoded
    )

    return _attach_filename_to_data_url(
        data_url,
        source_url,
    )


def _browser_fetch_data_url(
    driver,
    image_url: str
) -> str:

    script = r"""
        const url = arguments[0];
        const done = arguments[arguments.length - 1];

        fetch(url, {
            method: "GET",
            credentials: "include",
            cache: "no-store",
            referrer: window.location.href
        })
        .then(r => {
            if (!r.ok) throw new Error("HTTP " + r.status);
            return r.blob();
        })
        .then(blob => {
            const reader = new FileReader();
            reader.onloadend = () => done(reader.result || "");
            reader.onerror = () => done("");
            reader.readAsDataURL(blob);
        })
        .catch(() => done(""));
    """

    try:
        result = driver.execute_async_script(
            script,
            image_url,
        )

        if (
            isinstance(result, str)
            and result.startswith("data:image/")
        ):
            return _attach_filename_to_data_url(
                result,
                image_url,
            )
    except Exception:
        pass

    return ""



def _image_identity_key(source_url: str) -> str:
    """
    Stable identity for one real gallery image.

    Treat WordPress responsive/thumbnail copies as the same image:
      Product.jpg
      Product-510x680.jpg
      Product-510x680-1.jpg
      Product-100x100.jpg

    Normal product numbers elsewhere in the filename are preserved.
    """
    if not source_url:
        return ""

    try:
        if source_url.startswith("data:image/"):
            header = source_url.split(",", 1)[0]
            match = re.search(
                r"(?:^|;)(?:filename|name)=([^;,]+)",
                header,
                flags=re.IGNORECASE,
            )
            name = unquote(match.group(1)).strip() if match else ""
        else:
            name = unquote(
                urlsplit(source_url).path.rsplit("/", 1)[-1]
            ).strip()
    except Exception:
        name = ""

    if not name:
        return ""

    stem = name.rsplit(".", 1)[0] if "." in name else name

    # Remove only a WordPress generated size suffix at the END.
    stem = re.sub(
        r"-\d{2,5}x\d{2,5}(?:-\d+)?$",
        "",
        stem,
        flags=re.IGNORECASE,
    )

    # Same source image may also be exposed as "-scaled".
    stem = re.sub(
        r"-scaled$",
        "",
        stem,
        flags=re.IGNORECASE,
    )

    return stem.strip().lower()


def _rendered_gallery_data_urls(
    driver
) -> list[str]:

    data_urls = []
    seen_keys = set()

    selectors = (
        ".woocommerce-product-gallery img, "
        ".product-gallery img"
    )

    try:
        elements = driver.find_elements(
            By.CSS_SELECTOR,
            selectors,
        )
    except Exception:
        elements = []

    # Wilson can expose the SAME gallery image several times:
    # main image, thumbnail, hidden responsive image, slider clone.
    for element in elements:
        try:
            if driver.execute_script(
                "return !!arguments[0].closest('.related,.upsells,.slick-cloned,.cloned,.swiper-slide-duplicate,.flex-control-thumbs,.thumbnails,.product-thumbnails')",
                element,
            ):
                continue
            driver.execute_script(
                "arguments[0].scrollIntoView({block:'center'});",
                element,
            )

            time.sleep(0.25)

            current_src = driver.execute_script(
                "return arguments[0].currentSrc || "
                "arguments[0].src || "
                "arguments[0].getAttribute('data-large_image') || '';",
                element,
            )

            original_src = driver.execute_script(
                "const el = arguments[0];"
                "return el.getAttribute('data-large_image') || "
                "(el.closest('a') ? el.closest('a').href : '') || "
                "el.currentSrc || el.src || '';",
                element,
            )

            filename_source = original_src or current_src

            identity = _image_identity_key(
                filename_source or current_src
            )

            # Skip a duplicate DOM copy BEFORE downloading/capturing it.
            if identity and identity in seen_keys:
                continue

            data_url = ""

            # Best quality: browser-context fetch.
            if current_src:
                data_url = _browser_fetch_data_url(
                    driver,
                    current_src,
                )

                if data_url and filename_source:
                    data_url = _attach_filename_to_data_url(
                        data_url,
                        filename_source,
                    )

            # Fallback: screenshot the already rendered image.
            if not data_url:
                png = element.screenshot_as_png

                if png:
                    data_url = _data_url_from_bytes(
                        png,
                        "image/png",
                        filename_source,
                    )

            if not data_url:
                continue

            # Final dedupe from embedded original filename metadata.
            final_key = (
                _image_identity_key(data_url)
                or identity
            )

            if final_key and final_key in seen_keys:
                continue

            if final_key:
                seen_keys.add(final_key)

            data_urls.append(data_url)

            if len(data_urls) >= 60:
                break

        except Exception:
            continue

    return data_urls


def _gender_hint(
    soup: BeautifulSoup | None
) -> str | None:

    if not soup:
        return None

    # Size attributes have priority.
    form = soup.select_one(
        "form.variations_form, form.cart"
    )

    if not form:
        return None

    names = []

    for select in form.select("select"):
        name = " ".join(
            filter(
                None,
                [
                    select.get("name"),
                    select.get("id"),
                    select.get("data-attribute_name"),
                ],
            )
        ).lower()

        names.append(
            re.sub(
                r"[_\-]+",
                " ",
                name,
            )
        )

    joined = " ".join(names)

    if "women size" in joined or "women sizes" in joined:
        return "Women"

    if "men size" in joined or "men sizes" in joined:
        return "Men"

    # Explicit gender dropdown.
    for select in form.select("select"):
        key = (
            (select.get("name") or "")
            + " "
            + (select.get("id") or "")
        ).lower()

        if "gender" not in key:
            continue

        values = {
            _clean_text(
                option.get_text(
                    " ",
                    strip=True,
                )
            ).lower()
            for option in select.find_all(
                "option"
            )
        }

        has_male = "male" in values
        has_female = "female" in values

        if has_male and has_female:
            return "Unisex"

        if has_female:
            return "Women"

        if has_male:
            return "Men"

    return None


def scrape_wilsonjackets_product(url):
    # Static HTML first. This is more stable for product text/gallery URLs.
    static_soup = _static_page(url)

    title = _title_from_soup(
        static_soup
    )

    spec_text, short_desc = _specs_from_soup(
        static_soup
    )

    desc_html = _description_from_soup(
        static_soup,
        title,
    )

    gender_hint = _gender_hint(
        static_soup
    )

    static_images = _gallery_urls_from_soup(
        static_soup,
        url,
    )

    driver = create_driver()

    try:
        driver.get(url)

        # Wait for the ACTUAL product heading, not merely <body>.
        try:
            WebDriverWait(
                driver,
                20,
            ).until(
                EC.presence_of_element_located(
                    (
                        By.CSS_SELECTOR,
                        "h1.product-title, "
                        "h1.product_title, "
                        "h1.entry-title, "
                        "main h1",
                    )
                )
            )
        except Exception:
            # Still allow static HTML result to be used.
            pass

        # Let gallery/lazy images render.
        driver.execute_script(
            "window.scrollTo(0, 900);"
        )
        time.sleep(1.5)

        dynamic_soup = BeautifulSoup(
            driver.page_source,
            "lxml",
        )

        # Fill any missing text from Selenium DOM.
        if not title:
            title = _title_from_soup(
                dynamic_soup
            )

        if not spec_text:
            spec_text, short_desc = _specs_from_soup(
                dynamic_soup
            )

        if not desc_html:
            desc_html = _description_from_soup(
                dynamic_soup,
                title,
            )

        if not gender_hint:
            gender_hint = _gender_hint(
                dynamic_soup
            )

        dynamic_images = _gallery_urls_from_soup(
            dynamic_soup,
            url,
        )

        # Merge exact URLs first.
        image_urls = []

        for candidate in (
            dynamic_images
            + static_images
        ):
            if (
                candidate
                and candidate not in image_urls
            ):
                image_urls.append(
                    candidate
                )

        # Wilson blocks direct image requests from Streamlit.
        # Therefore capture image bytes from the rendered browser session.
        rendered = _rendered_gallery_data_urls(
            driver
        )

        # Browser-captured images already contain the protected image bytes.
        # They have been deduplicated by original source image identity.
        # Keep the original gallery order, even when only some photos rendered.
        raw = dynamic_images or static_images
        captured = {_image_identity_key(x): x for x in rendered}
        if raw and any(_image_identity_key(x) in captured for x in raw):
            final_images = [captured.get(_image_identity_key(x), x) for x in raw]
        else:
            final_images = rendered or raw

        return {
            "title": title,
            "price": "0",
            "desc": desc_html,
            "short_desc": short_desc,
            "spec_text": spec_text,
            "images": final_images,
            "gender_hint": gender_hint,
            "canonical_url": url,
        }

    finally:
        try:
            driver.quit()
        except Exception:
            pass
