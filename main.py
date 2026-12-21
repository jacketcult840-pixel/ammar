"""Compatibility facade for older imports.

New code should use pipeline.prepare_product + wordpress_uploader.upload_product.
"""
from pipeline import prepare_product
from wordpress_uploader import upload_product


def start_automation(product_url, site_config):
    logs = []
    prepared = prepare_product(product_url, "WordPress", log=logs.append)
    for message in logs:
        yield message
    upload_logs = []
    live_url = upload_product(prepared, site_config, log=upload_logs.append)
    for message in upload_logs:
        yield message
    yield ("FINISH", live_url)
