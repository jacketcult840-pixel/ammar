"""Compatibility facade for older imports."""
from pipeline import prepare_product
from wordpress_uploader import upload_product


def start_shopify_automation(product_url, site_config):
    prepared = prepare_product(product_url, "Shopify")
    return upload_product(prepared, site_config)
