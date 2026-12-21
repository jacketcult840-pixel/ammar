import html
import streamlit as st

import config
from pipeline import prepare_product
from wordpress_uploader import upload_product

st.set_page_config(page_title="Product Automation Tool", page_icon="⚡", layout="wide")

st.markdown(
    """
    <style>
    .stButton>button {width:100%; border-radius:10px; height:3.5em; font-weight:bold;}
    .status-card {padding:9px 12px; border-radius:6px; background:#f0f2f6;
                  margin-bottom:5px; border-left:4px solid #ff4b4b; font-size:14px;}
    .site-tag {padding:3px 9px; border-radius:5px; background:#e1e4e8;
               font-size:12px; font-weight:bold; display:inline-block; margin-bottom:8px;}
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("⚡ Bulk Product Uploader — Optimized")
st.caption("Source is scraped/prepared once per product, then reused for every selected target store.")

st.sidebar.header("⚙️ Configuration")
source = st.sidebar.radio("Product Source", ["WordPress", "Shopify"])
mode = st.sidebar.radio("Select Mode", ["Single Product", "Bulk Upload"])
st.sidebar.divider()

st.sidebar.subheader("🏥 Target Websites")
store_names = list(config.STORES.keys())
selected_site_names = st.sidebar.multiselect(
    "Upload to:",
    options=store_names,
    default=[store_names[0]] if store_names else [],
)

with st.sidebar.expander("⚡ Performance settings"):
    st.write(f"Max images: **{config.MAX_IMAGES}**")
    st.write(f"Image prepare workers: **{config.IMAGE_PREP_WORKERS}**")
    st.write(f"Image upload workers: **{config.IMAGE_UPLOAD_WORKERS}**")
    st.write(f"WebP quality/method: **{config.IMAGE_QUALITY}/{config.IMAGE_METHOD}**")

if mode == "Single Product":
    product_url = st.text_input("🔗 Product URL", placeholder="Paste source product URL...")
    urls = [product_url.strip()] if product_url.strip() else []
else:
    bulk_input = st.text_area(
        "📋 Paste Multiple URLs (one per line)",
        placeholder="https://example.com/product-1\nhttps://example.com/product-2",
        height=220,
    )
    urls = list(dict.fromkeys(u.strip() for u in bulk_input.splitlines() if u.strip()))

if st.button("🚀 Start Processing", type="primary"):
    if not urls:
        st.warning("Please provide at least one product URL.")
        st.stop()
    if not selected_site_names:
        st.error("Please select at least one target website.")
        st.stop()
    if not config.OPENAI_API_KEY:
        st.error("OPENAI_API_KEY is missing. Add it in Streamlit Secrets or environment variables.")
        st.stop()

    invalid_sites = []
    for site_name in selected_site_names:
        missing = config.missing_store_credentials(config.STORES[site_name])
        if missing:
            invalid_sites.append(f"{site_name}: {', '.join(missing)}")
    if invalid_sites:
        st.error("Missing target credentials:\n\n" + "\n\n".join(invalid_sites))
        st.stop()

    total_uploads = len(urls) * len(selected_site_names)
    completed_uploads = 0
    overall_progress = st.progress(0.0, text="Starting...")

    for index, url in enumerate(urls, 1):
        st.subheader(f"📦 Product {index}/{len(urls)}")
        st.code(url, language=None)

        source_status = st.empty()
        source_logs = []

        def source_log(message):
            source_logs.append(str(message))
            source_status.markdown(
                "".join(f'<div class="status-card">{html.escape(str(m))}</div>' for m in source_logs[-4:]),
                unsafe_allow_html=True,
            )

        try:
            prepared = prepare_product(url, source, log=source_log)
            st.success(
                f"✅ Source prepared once: {prepared.title} | "
                f"{len(prepared.prepared_images)} images | {prepared.gender}"
            )
        except Exception as exc:
            st.error(f"❌ Source preparation failed: {exc}")
            # Count all target attempts for this failed source as completed/failed.
            completed_uploads += len(selected_site_names)
            overall_progress.progress(
                min(completed_uploads / total_uploads, 1.0),
                text=f"{completed_uploads}/{total_uploads} target uploads processed",
            )
            st.divider()
            continue

        for site_name in selected_site_names:
            site_config = config.STORES[site_name]
            st.markdown(
                f'<div class="site-tag">Uploading to: {site_name}</div>',
                unsafe_allow_html=True,
            )
            site_status = st.empty()
            site_logs = []

            def site_log(message, _logs=site_logs, _area=site_status):
                _logs.append(str(message))
                _area.markdown(
                    "".join(f'<div class="status-card">{html.escape(str(m))}</div>' for m in _logs[-4:]),
                    unsafe_allow_html=True,
                )

            try:
                live_url = upload_product(prepared, site_config, log=site_log)
                st.success(f"✅ Live on {site_name}: [View Product]({live_url})")
            except Exception as exc:
                message = str(exc)
                if message.startswith("SKIPPED:"):
                    st.warning(f"⏭️ {site_name}: {message}")
                else:
                    st.error(f"❌ {site_name}: {message}")
            finally:
                completed_uploads += 1
                overall_progress.progress(
                    min(completed_uploads / total_uploads, 1.0),
                    text=f"{completed_uploads}/{total_uploads} target uploads processed",
                )

        # Drop references to image bytes before moving to the next product.
        del prepared
        st.divider()

    overall_progress.progress(1.0, text="Finished")
    st.success("✅ Bulk processing finished. Failed/skipped targets did not stop the rest of the job.")

st.info("Images are prepared once per source product and reused across selected target websites.")
