from __future__ import annotations

import re
import time
from urllib.parse import urlparse, urlunparse

from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

from browser_utils import create_driver
from scraper_wordpress import clean_image_url, parse_wordpress_html, scrape_wordpress_product

BLOCKED_WORDS = [
    "logo", "icon", "sprite", "size-chart", "sizechart",
    "footer", "header", "master-file", "ai-master",
    "size-guide", "svgviewer", "sitejabber", "secured",
    "google-trusted-store", "money-back", "trust-badge",
    "payment", "visa", "mastercard", "facebook", "twitter",
    "group-3", "all-01-scaled",
]

BLOCKED_URLS = {
    "https://primejackets.com/wp-content/uploads/2026/01/payment-logo-change-for-pj.webp",
    "https://primejackets.com/wp-content/uploads/2025/09/all-01-scaled.png",
    "https://primejackets.com/wp-content/uploads/2025/09/1.png",
    "https://primejackets.com/wp-content/uploads/2025/09/2.png",
}

EXACT_BLOCKED_FILENAMES = {
    "1.png", "2.png", "1.jpg", "2.jpg", "1.webp", "2.webp", "all-01-scaled.png"
}


def looks_like_product_image(url: str):
    if not url:
        return False, "empty"
    url = clean_image_url(url)
    low = url.lower()
    if url in BLOCKED_URLS:
        return False, "blocked-url"
    if any(x in low for x in BLOCKED_WORDS):
        return False, "blocked-word"
    filename = low.split("/")[-1]
    if filename in EXACT_BLOCKED_FILENAMES:
        return False, "blocked-exact-filename"
    if not any(low.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp", ".avif")):
        return False, "not-image-extension"
    size_match = re.search(r"(\d+)x(\d+)", low)
    if size_match:
        w, h = int(size_match.group(1)), int(size_match.group(2))
        if w < 120 or h < 120:
            return False, "too-small-thumb"
    return True, "ok"


def _root_product_candidate(url: str) -> str | None:
    parsed = urlparse(url)
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0].lower() == "product":
        new_path = "/" + "/".join(parts[1:])
        return urlunparse((parsed.scheme, parsed.netloc, new_path, "", "", ""))
    return None


def _merge(primary: dict, fallback: dict) -> dict:
    out = dict(primary or {})
    for key in ("title", "price", "desc", "short_desc", "spec_text", "gender_hint", "canonical_url"):
        cur = out.get(key)
        if (not cur or cur == "0") and fallback.get(key):
            out[key] = fallback[key]
    if not out.get("images") and fallback.get("images"):
        out["images"] = list(fallback["images"])
    return out


def scrape_product_full(url: str, debug: bool = False):
    """Full rendered-page fallback: title, price, specs, images and gender hint."""
    logs = []

    def log(message):
        print(message)
        logs.append(message)

    driver = None
    best = {}

    try:
        log("🧭 Full Selenium product fallback started...")
        driver = create_driver()

        candidates = [url]
        root = _root_product_candidate(url)
        if root and root not in candidates:
            candidates.append(root)

        attempted = set()
        for candidate in candidates:
            if candidate in attempted:
                continue
            attempted.add(candidate)

            try:
                driver.get(candidate)
                WebDriverWait(driver, 12).until(
                    EC.presence_of_element_located((By.TAG_NAME, "body"))
                )

                # Wait briefly for one of the key product markers; do not enforce all of them.
                try:
                    WebDriverWait(driver, 8).until(
                        lambda d: d.find_elements(By.CSS_SELECTOR, "h1.product_title, h1.entry-title, form.variations_form, p.price")
                    )
                except Exception:
                    pass

                # Trigger common lazy/deferred scripts and product DOM hydration.
                try:
                    driver.execute_script("window.scrollTo(0, document.body.scrollHeight * 0.35);")
                    time.sleep(0.4)
                    driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                    time.sleep(0.6)
                    driver.execute_script("window.scrollTo(0, 0);")
                except Exception:
                    pass

                parsed = parse_wordpress_html(driver.page_source, driver.current_url or candidate)
                best = _merge(best, parsed)

                log(
                    "🎯 Selenium recovered: "
                    f"title={'yes' if best.get('title') else 'no'}, "
                    f"price={best.get('price') or '0'}, "
                    f"images={len(best.get('images') or [])}"
                )

                # Source price is intentionally ignored by this project.
                if best.get("title") and best.get("spec_text") and best.get("images"):
                    break
            except Exception as exc:
                log(f"⚠️ Selenium candidate failed: {type(exc).__name__}: {exc}")

        # Last rescue: the fast scraper includes WooCommerce Store API fallback.
        if (not best.get("title")) or (not best.get("spec_text")) or (not best.get("images")):
            try:
                api_data = scrape_wordpress_product(best.get("canonical_url") or root or url)
                best = _merge(best, api_data)
                log(
                    "🛟 API/HTTP rescue: "
                    f"title={'yes' if best.get('title') else 'no'}, "
                    f"price={best.get('price') or '0'}, "
                    f"images={len(best.get('images') or [])}"
                )
            except Exception as exc:
                log(f"⚠️ API/HTTP rescue failed: {type(exc).__name__}: {exc}")

    except Exception as exc:
        log(f"⚠️ Selenium Error: {type(exc).__name__}: {exc}")
    finally:
        try:
            if driver:
                driver.quit()
        except Exception:
            pass

    if debug:
        return best, logs
    return best


def scrape_product_images(url: str, debug: bool = False):
    """Compatibility wrapper used by older code paths."""
    data, logs = scrape_product_full(url, debug=True)
    images = []
    for src in data.get("images") or []:
        ok, reason = looks_like_product_image(src)
        if ok and src not in images:
            images.append(src)
        elif debug:
            logs.append(f"❌ Rejected {src} → {reason}")

    if debug:
        logs.append(f"🎯 Selenium accepted images: {len(images)}")
        return images, logs
    return images
