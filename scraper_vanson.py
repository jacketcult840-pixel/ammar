import re
from bs4 import BeautifulSoup

from http_client import make_session, TIMEOUT


def scrape_vanson_product(url):
    session = make_session()
    response = session.get(url, timeout=TIMEOUT)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "lxml")

    title_tag = soup.select_one("h1.product_title, h1.entry-title, h1")
    title = title_tag.get_text(strip=True) if title_tag else ""

    price = "0"
    price_tag = soup.select_one(
        ".price ins .woocommerce-Price-amount bdi, .price .woocommerce-Price-amount bdi, .price"
    )
    if price_tag:
        match = re.search(r"(\d+(?:\.\d+)?)", price_tag.get_text(" ", strip=True).replace(",", ""))
        if match:
            price = match.group(1)

    desc_html = ""
    desc_box = soup.select_one("#tab-description, .woocommerce-Tabs-panel--description")
    if desc_box:
        for h2 in desc_box.find_all("h2"):
            text = h2.get_text(strip=True)
            if text and text.lower() != "description":
                desc_html = f"<h2>{text}</h2>"
                break
    if not desc_html and title:
        desc_html = f"<h2>{title}</h2>"

    specs = []
    container = soup.select_one(".short-description__content, .woocommerce-product-details__short-description, #tab-description")
    if container:
        for li in container.find_all("li"):
            text = li.get_text(" ", strip=True)
            if ":" in text and text not in specs:
                if text.lower().startswith("closure:"):
                    text = "Front:" + text.split(":", 1)[1]
                specs.append(text)

    spec_text = "\n".join(specs)
    short_desc = (
        "<strong>Product Specifications:</strong><br><br>" + spec_text.replace("\n", "<br>")
        if spec_text else ""
    )

    from gallery_images import gallery
    images = gallery(soup, url)

    return {
        "title": title,
        "price": price,
        "desc": desc_html,
        "short_desc": short_desc,
        "spec_text": spec_text,
        "images": images,
    }
