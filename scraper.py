import re
from bs4 import BeautifulSoup

from http_client import make_session, TIMEOUT

SPEC_LABELS = [
    "Material", "Inner", "Front", "Closure", "Collar",
    "Style", "Pockets", "Sleeves", "Cuffs", "Color"
]


def scrape_product(url):
    session = make_session()
    response = session.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "lxml")

    title_tag = soup.select_one(
        "h1, .product__title, .product-single__title, h1[itemprop='name'], span#productTitle"
    )
    title = title_tag.get_text(strip=True) if title_tag else ""

    price_tag = soup.select_one(
        ".price, .product__price, .price-item--sale, [data-product-price], span.money"
    )
    raw_price = price_tag.get_text(" ", strip=True) if price_tag else "0"
    price_match = re.search(r"(\d+(?:\.\d+)?)", raw_price.replace(",", "").replace("$", ""))
    price = price_match.group(1) if price_match else "0"

    desc = ""
    desc_panel = soup.select_one(
        ".woocommerce-Tabs-panel--description, .product__description, "
        ".product-single__description, div#tab-description, .rte, "
        "#shopify-section-product-template .description"
    )
    if desc_panel:
        if "themovieattire.com" in url.lower():
            all_h2 = desc_panel.find_all("h2")
            target_text = ""
            for h2_tag in all_h2:
                text = h2_tag.get_text(strip=True)
                if text and text.lower() != "description":
                    target_text = text
                    break
            if target_text:
                desc = f"<h2>{target_text}</h2>"
            elif title:
                desc = f"<h2>{title}</h2>"
        else:
            h2 = desc_panel.find("h2")
            if h2:
                desc = f"<h2>{h2.get_text(strip=True)}</h2>"

    specs = []
    full_text = soup.get_text("\n", strip=True)
    for label in SPEC_LABELS:
        match = re.search(rf"{label}\s*[:\-]\s*(.+)", full_text, re.IGNORECASE)
        if match:
            value = match.group(1).split("\n")[0].strip()
            normalized_label = "Front" if label.lower() == "closure" else label
            item = f"{normalized_label}: {value}"
            if item not in specs:
                specs.append(item)

    spec_text = "\n".join(specs)
    short_desc = (
        "<strong>Product Specifications:</strong><br><br>" + spec_text.replace("\n", "<br>")
        if spec_text else ""
    )

    return {
        "title": title,
        "price": price,
        "desc": desc,
        "short_desc": short_desc,
        "spec_text": spec_text,
        "images": [],
    }
