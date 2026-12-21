from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from io import BytesIO
import base64
import re
from urllib.parse import urlsplit, unquote

from PIL import Image, ImageOps, UnidentifiedImageError, ImageChops, ImageStat
from dataclasses import replace
from gallery_images import acceptable, photo_key

import config
from http_client import make_session, TIMEOUT

Image.MAX_IMAGE_PIXELS = 40_000_000


@dataclass(slots=True)
class PreparedImage:
    source_url: str
    filename: str
    display_name: str
    content: bytes
    aliases: tuple = ()
    pixels: int = 0
    preview: bytes = b""


def _safe_basename(image_url: str, index: int) -> tuple[str, str]:
    """
    Preserve the ORIGINAL source image basename.

    Wilson protected images are passed as data URLs like:
        data:image/jpeg;filename=Joao-Fonseca-2026-French-Open-T-Shirt.jpg;base64,...

    Output becomes:
        Joao-Fonseca-2026-French-Open-T-Shirt.webp
    """
    name = ""

    if image_url.startswith("data:image/"):
        header = image_url.split(",", 1)[0]

        match = re.search(
            r"(?:^|;)(?:filename|name)=([^;,]+)",
            header,
            flags=re.IGNORECASE,
        )

        if match:
            name = unquote(match.group(1)).strip()
    else:
        name = urlsplit(image_url).path.rsplit("/", 1)[-1].strip()

    if not name:
        name = f"product-{index}"

    # Remove only the source extension first.
    stem = name.rsplit(".", 1)[0] if "." in name else name

    # Remove WordPress generated thumbnail-size suffixes from the END only.
    #
    # Examples:
    #   Product-Name-510x680        -> Product-Name
    #   Product-Name-510x680-1      -> Product-Name
    #   Product-Name-300x400-2      -> Product-Name
    #
    # Normal numbers elsewhere in the filename are preserved.
    stem = re.sub(
        r"-\d{2,5}x\d{2,5}(?:-\d+)?$",
        "",
        stem,
        flags=re.IGNORECASE,
    )

    # Keep original letters/case/hyphens/underscores as much as possible.
    # Only filesystem/media-unsafe characters are replaced.
    stem = re.sub(r"[^A-Za-z0-9._-]+", "-", stem).strip("-._")

    if not stem:
        stem = f"product-{index}"

    display = stem.replace("-", " ").replace("_", " ").strip()

    return f"{stem}.webp", display


def _decode_data_url(value: str) -> bytes:
    header, encoded = value.split(",", 1)

    if ";base64" not in header.lower():
        raise ValueError("unsupported non-base64 data image")

    return base64.b64decode(encoded, validate=False)


def _download_image(image_url: str) -> bytes:
    # Wilson protected images may be passed directly as browser-captured
    # base64 data URLs.
    if image_url.startswith("data:image/"):
        return _decode_data_url(image_url)

    session = make_session()
    parsed = urlsplit(image_url)
    referer = (
        f"{parsed.scheme}://{parsed.netloc}/"
        if parsed.scheme and parsed.netloc
        else ""
    )

    response = session.get(
        image_url,
        timeout=TIMEOUT,
        stream=True,
        allow_redirects=True,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/152.0.0.0 Safari/537.36"
            ),
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": referer,
        },
    )
    response.raise_for_status()

    max_download = 25 * 1024 * 1024
    data = bytearray()

    for chunk in response.iter_content(chunk_size=256 * 1024):
        if not chunk:
            continue

        data.extend(chunk)

        if len(data) > max_download:
            raise ValueError("image is larger than 25 MB")

    return bytes(data)


def _prepare_one(image_url: str, index: int) -> PreparedImage:
    data = _download_image(image_url)

    try:
        with Image.open(BytesIO(data)) as opened:
            opened = ImageOps.exif_transpose(opened)
            img = opened.convert("RGB")
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"invalid image: {exc}") from exc

    target = config.IMAGE_SIZE
    orig_w, orig_h = img.size
    if max(img.size) < 180 or min(img.size) < 80:
        img.close()
        raise ValueError("thumbnail or tracking pixel")

    if orig_w == target and orig_h == target:
        final = img
    else:
        scale = min(
            target / max(orig_w, 1),
            target / max(orig_h, 1),
        )

        new_w = max(1, int(round(orig_w * scale)))
        new_h = max(1, int(round(orig_h * scale)))

        resized = img.resize(
            (new_w, new_h),
            Image.Resampling.LANCZOS,
        )

        final = Image.new(
            "RGB",
            (target, target),
            "white",
        )

        final.paste(
            resized,
            (
                (target - new_w) // 2,
                (target - new_h) // 2,
            ),
        )

        resized.close()
        img.close()

    buffer = BytesIO()

    try:
        preview = final.resize((64, 64), Image.Resampling.LANCZOS).tobytes()
        final.save(
            buffer,
            format="WEBP",
            quality=config.IMAGE_QUALITY,
            method=config.IMAGE_METHOD,
        )

        content = buffer.getvalue()

    finally:
        final.close()
        buffer.close()

    filename, display_name = _safe_basename(
        image_url,
        index,
    )

    return PreparedImage(
        source_url=image_url,
        filename=filename,
        display_name=display_name,
        content=content,
        pixels=orig_w * orig_h,
        preview=preview,
    )


def _slide(url, index):
    choices = (str(url), *getattr(url, "alternatives", ()))
    for candidate in choices:
        try:
            photo = _prepare_one(candidate, index)
            return replace(photo, aliases=tuple(dict.fromkeys((candidate, str(url)))))
        except Exception as exc:
            failure = exc
    raise failure


def _same(a, b):
    if a.content == b.content:
        return True
    if not a.preview or not b.preview:
        return False
    # Compare all RGB channels, including local differences such as small logos.
    x = Image.frombytes("RGB", (64,64), a.preview)
    y = Image.frombytes("RGB", (64,64), b.preview)
    d = ImageChops.difference(x,y)
    if max(ImageStat.Stat(d).mean) > 2.5:
        return False
    return max(hi for lo,hi in d.resize((16,16), Image.Resampling.BOX).getextrema()) <= 15


def unique_photos(images, protect=()):
    out = []
    protected = {photo_key(url) for url in protect if url}
    for photo in images:
        keys = set(map(photo_key, photo.aliases or (photo.source_url,)))
        for i, old in enumerate(out):
            other = set(map(photo_key, old.aliases or (old.source_url,)))
            separate = protected & keys and protected & other and not keys & other
            if not keys & other and (not _same(old, photo) or (separate and old.content != photo.content)):
                continue
            best = photo if photo.pixels > old.pixels else old
            urls = (old.source_url, *old.aliases, photo.source_url, *photo.aliases)
            out[i] = replace(best, aliases=tuple(dict.fromkeys(urls)))
            break
        else:
            out.append(photo)
    return out


def prepare_images(image_urls, log=None, protect=()):
    urls = list(dict.fromkeys(u for u in image_urls if u and acceptable(u)))[:120]
    if not urls:
        return []

    prepared: dict[int, PreparedImage] = {}
    workers = min(
        config.IMAGE_PREP_WORKERS,
        len(urls),
    )

    with ThreadPoolExecutor(
        max_workers=workers,
        thread_name_prefix="image-prep",
    ) as executor:

        futures = {
            executor.submit(
                _slide,
                url,
                i,
            ): (i, url)
            for i, url in enumerate(urls, 1)
        }

        for future in as_completed(futures):
            i, _url = futures[future]

            try:
                prepared[i] = future.result()

                if log:
                    log(
                        f"✅ Image {i}/{len(urls)} prepared"
                    )

            except Exception as exc:
                if log:
                    log(
                        f"⚠️ Image {i} skipped: {exc}"
                    )

    photos = unique_photos([prepared[i] for i in sorted(prepared)], protect)
    if log:
        log(f"Gallery: {len(urls)} candidates, {len(prepared)-len(photos)} duplicates, {len(urls)-len(prepared)} skipped.")
    return photos[:max(1, config.MAX_IMAGES)]
