# Product Automation Tool — Optimized

This is the refactored version of the Streamlit bulk product uploader.

## What changed

- A source product is **scraped only once**, even when uploading to multiple target stores.
- OpenAI content generation runs **once per source product**, not once per target store.
- Source images are downloaded, resized, and converted to WebP **once**, then the prepared bytes are reused for every target store.
- Image preparation and WordPress media uploads use a controlled maximum of **3 workers**.
- WebP conversion uses `quality=88` and `method=4` instead of CPU-heavy lossless/method-6 encoding.
- Selenium is now a **fallback**, not the default image scraper.
- Wilson product data + images are collected in **one browser session**.
- Selenium uses the installed `chromedriver` first and only falls back to `webdriver-manager` when required.
- Fixed long hard-coded browser sleeps were replaced with explicit waits plus short lazy-load scroll waits.
- Browser image downloads are disabled while scraping to lower RAM and bandwidth usage; image URLs are still read from DOM attributes.
- Each product and each target store has isolated error handling, so one failure does not stop the whole bulk job.
- HTTP calls have connect/read timeouts and safe GET retries.
- Shopify uploads are limited by the same `MAX_IMAGES` setting as WordPress products.
- `Inner: Polyester Lining` is forced on every product. Any source `Inner` value is replaced; other source specifications are preserved.
- Credentials are no longer stored in `config.py`.

## Important security action

The old `config.py` contained live WooCommerce keys, WordPress application passwords, and an OpenAI API key. **Rotate/revoke those old credentials before putting this project on GitHub**, even if your repository will be private.

## Files

- `app.py` — Streamlit UI and bulk orchestration.
- `pipeline.py` — prepare-once source pipeline.
- `wordpress_uploader.py` — target store duplicate check, media upload, product creation, variation creation.
- `image_pipeline.py` — download, resize, WebP conversion, in-memory cache for each product.
- `http_client.py` — shared HTTP settings/retries.
- `browser_utils.py` — lightweight reusable Selenium configuration.
- `scraper*.py` — source-specific scrapers and Selenium fallbacks.
- `openai_writer.py` — existing content-generation rules with environment-based API configuration.
- `config.py` — environment/Streamlit secret loader.

## GitHub / local setup

### 1. Install packages

```bash
pip install -r requirements.txt
```

Chrome/Chromium must also be installed. Linux deployments that support `packages.txt` will install:

```text
chromium
chromium-driver
```

### 2. Local secrets

Copy:

```text
.env.example
```

to:

```text
.env
```

Then replace every `replace_me` value with the real credential. `.env` is ignored by Git.

### 3. Streamlit Community Cloud secrets

Copy the values from `.streamlit/secrets.toml.example` into the **Secrets** section of your Streamlit app. Do not commit a real `.streamlit/secrets.toml` file.

### 4. Run locally

```bash
streamlit run app.py
```

## Performance defaults

```text
MAX_IMAGES=60
IMAGE_SIZE=1024
IMAGE_QUALITY=88
IMAGE_METHOD=4
IMAGE_PREP_WORKERS=3
IMAGE_UPLOAD_WORKERS=3
REQUEST_CONNECT_TIMEOUT=10
REQUEST_READ_TIMEOUT=45
```

Do not increase image workers aggressively. Three workers is intentionally conservative so WordPress/PHP hosting is not flooded with simultaneous media requests.

## Processing model

Old flow:

```text
Product -> Store 1: scrape + AI + images + upload
        -> Store 2: scrape + AI + images + upload
        -> Store 3: scrape + AI + images + upload
```

New flow:

```text
Product
  -> scrape once
  -> AI once
  -> prepare images once
  -> upload prepared data to Store 1
  -> upload prepared data to Store 2
  -> upload prepared data to Store 3
```

## Notes

- Target stores are uploaded sequentially for stability and to avoid SKU races. Images inside one target store are uploaded concurrently (up to 3 at a time).
- The existing wildcard WooCommerce variation behavior is preserved. This avoids changing the current size-dropdown behavior unexpectedly.
- If a target store fails, the next selected store is still processed.
- If source preparation fails, the tool skips that source URL and continues with the next URL.
