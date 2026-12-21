import re
from bs4 import BeautifulSoup

from http_client import make_session, TIMEOUT

SPEC_LABELS = [
    "Material", "Inner", "Front", "Closure", "Collar",
    "Style", "Pockets", "Sleeves", "Cuffs", "Color"
]


def scrape_shopify_product(url):
    json_url = url.rstrip("/") + ".js"
    session = make_session()
    response = session.get(json_url, timeout=TIMEOUT)
    response.raise_for_status()
    data = response.json()

    title = (data.get("title") or "").strip()

    price = "0"
    raw_price = data.get("price")
    if raw_price is not None:
        try:
            price = f"{float(raw_price) / 100:g}"
        except Exception:
            pass

    desc_html_source = data.get("description") or ""
    soup = BeautifulSoup(desc_html_source, "lxml")
    desc = ""
    h2 = soup.find("h2")
    if h2:
        desc = f"<h2>{h2.get_text(strip=True)}</h2>"

    full_text = soup.get_text("\n", strip=True)
    specs = []
    for label in SPEC_LABELS:
        match = re.search(rf"{label}\s*[:\-]\s*(.+)", full_text, re.IGNORECASE)
        if match:
            value = match.group(1).split("\n")[0].strip()
            normalized = "Front" if label.lower() == "closure" else label
            item = f"{normalized}: {value}"
            if item not in specs:
                specs.append(item)

    spec_text = "\n".join(specs)
    short_desc = (
        "<strong>Product Specifications:</strong><br><br>" + spec_text.replace("\n", "<br>")
        if spec_text else ""
    )

    images = []
    for image in data.get("images", []):
        if not image:
            continue
        if image.startswith("//"):
            image = "https:" + image
        # Keep signed URLs and version keys. Image preparation handles duplicates.
        if image not in images:
            images.append(image)

    return {
        "title": title,
        "price": price,
        "desc": desc,
        "short_desc": short_desc,
        "spec_text": spec_text,
        "images": images,
    }
