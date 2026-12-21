import os

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

try:
    import streamlit as st
except Exception:  # streamlit is optional for CLI use
    st = None


def _get_secret(name: str, default: str = "") -> str:
    """Read from Streamlit secrets first, then environment variables."""
    if st is not None:
        try:
            if name in st.secrets:
                return str(st.secrets[name])
        except Exception:
            pass
    return os.getenv(name, default)


STORE_DEFINITIONS = {
    "Voggaci": ("VOGGACI", "https://voggaci.com"),
    "The Movie Attire": ("THE_MOVIE_ATTIRE", "https://themovieattire.com"),
    "Nyoshopping": ("NYOSHOPPING", "https://nyoshopping.com"),
    "Jacket Cult": ("JACKET_CULT", "https://jacketcult.shop"),
    "Maher Outfits": ("MAHER_OUTFITS", "https://maheroutfits.com"),
    "Urbn Leather": ("URBN_LEATHER", "https://urbnleather.com"),
}


def _build_store(prefix: str, default_url: str) -> dict:
    return {
        "STORE_URL": _get_secret(f"{prefix}_STORE_URL", default_url).rstrip("/"),
        "CK": _get_secret(f"{prefix}_CK"),
        "CS": _get_secret(f"{prefix}_CS"),
        "WP_USER": _get_secret(f"{prefix}_WP_USER"),
        "WP_PASS": _get_secret(f"{prefix}_WP_PASS"),
    }


STORES = {
    display_name: _build_store(prefix, default_url)
    for display_name, (prefix, default_url) in STORE_DEFINITIONS.items()
}

OPENAI_API_KEY = _get_secret("OPENAI_API_KEY")
OPENAI_MODEL = _get_secret("OPENAI_MODEL", "gpt-4.1-mini")

MAX_IMAGES = int(_get_secret("MAX_IMAGES", "60") or 60)
IMAGE_SIZE = int(_get_secret("IMAGE_SIZE", "1024") or 1024)
IMAGE_QUALITY = int(_get_secret("IMAGE_QUALITY", "88") or 88)
IMAGE_METHOD = int(_get_secret("IMAGE_METHOD", "4") or 4)
IMAGE_PREP_WORKERS = max(1, min(int(_get_secret("IMAGE_PREP_WORKERS", "3") or 3), 4))
IMAGE_UPLOAD_WORKERS = max(1, min(int(_get_secret("IMAGE_UPLOAD_WORKERS", "3") or 3), 4))

REQUEST_CONNECT_TIMEOUT = int(_get_secret("REQUEST_CONNECT_TIMEOUT", "10") or 10)
REQUEST_READ_TIMEOUT = int(_get_secret("REQUEST_READ_TIMEOUT", "45") or 45)

SIZES = ["XXS", "XS", "S", "M", "L", "XL", "2XL", "3XL", "4XL"]


def missing_store_credentials(store: dict) -> list[str]:
    required = ["STORE_URL", "CK", "CS", "WP_USER", "WP_PASS"]
    return [key for key in required if not store.get(key)]
