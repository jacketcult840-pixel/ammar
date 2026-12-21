"""Compatibility wrapper. Wilson images are now extracted in the same browser pass as product data."""
from scraper_wilsonjackets import scrape_wilsonjackets_product


def scrape_wilsonjackets_images(url):
    return scrape_wilsonjackets_product(url).get("images", [])
