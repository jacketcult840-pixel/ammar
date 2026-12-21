"""Product gallery selection. Alternatives for a slide are never separate photos."""
import re
from html import unescape
from urllib.parse import urljoin, urlsplit, unquote, parse_qsl, urlencode

_SKIP = re.compile(r'(?:^|[-_. /])(?:size[-_ ]?(?:guide|cart|chart)s?|sizing[-_ ]?chart|measurement[-_ ]?chart|payment|placeholder|spinner|loader|badge|banner|favicon|icon|sprite|swatch|watermark|trustpilot|paypal)(?:[-_. /]|$)', re.I)
_BAD = {'related','related-products','upsells','up-sells','cross-sells','recently-viewed',
        'recommendations','slick-cloned','cloned','clone','swiper-slide-duplicate',
        'flex-control-thumbs','product-thumbnails','thumbnails','zoomImg','size-chart',
        'product-recommendations','product-card','product-small','product-grid-item','product-loop'}
_DIM = re.compile(r'-\d{2,5}x\d{2,5}(?=\.[^.]+$)',re.I)


class GalleryURL(str):
    def __new__(cls, value, alternatives=()):
        obj = super().__new__(cls, value)
        obj.alternatives = tuple(alternatives)
        return obj


def photo_key(url):
    if url.startswith("data:"):
        return url
    p = urlsplit(url)
    query = [(k,v) for k,v in parse_qsl(p.query) if k.lower() not in
             {'w','width','h','height','quality','q','resize','format','auto','dpr','fit','ssl','ver'}]
    return (p.hostname, _DIM.sub('',unquote(p.path)), urlencode(query))


def acceptable(url):
    if url.startswith('data:image/'):
        return True
    try:
        p = urlsplit(url)
        name = unquote(p.path.split('/')[-1])
        if p.scheme not in ('http','https') or not p.hostname or not name:
            return False
        if _SKIP.search(name) or re.fullmatch(r'(?:[a-z0-9]+[-_])?logo(?:[-_]\d+x\d+)?\.\w+',name,re.I):
            return False
        return not re.search(r'\.(svg|gif|mp4|webm|pdf|html?)$',name,re.I)
    except ValueError:
        return False


def _excluded(el):
    for node in [el, *el.parents]:
        if _BAD.intersection(node.get('class', [])):
            return True
        if node.name == 'main':
            break
        if node.name in ('header','footer','nav','aside'):
            return True
    return False


def _slot(node, base):
    img = node if node.name == 'img' else node.find('img')
    a = node if node.name == 'a' else node.find('a',href=True) or node.find_parent('a')
    sources = []
    def add(raw, anchor=False):
        if not isinstance(raw,str) or not raw.strip() or raw.strip().startswith(('#','data:')):
            return
        try:
            url = urljoin(base,unescape(raw.strip()))
            if anchor and not re.search(r'\.(jpe?g|jpe|png|webp|avif|jfif)$',urlsplit(url).path,re.I):
                return
            if acceptable(url) and url not in sources:
                sources.append(url)
        except ValueError:
            pass
    if img:
        if _SKIP.search(img.get('alt','')) or 'zoomImg' in img.get('class',[]):
            return
        add(img.get('data-large_image'))
        add(img.get('data-zoom-image'))
    if a:
        add(a.get('href'), True)
    if img:
        ranked = []
        for key in ('data-lazy-srcset','data-srcset','srcset'):
            for item in img.get(key,'').split(','):
                bits = item.strip().split()
                if len(bits)==2 and re.fullmatch(r'[0-9]+(?:\.[0-9]+)?[wx]',bits[-1]):
                    ranked.append((float(bits[-1][:-1]),bits[0]))
        for _,url in sorted(ranked,reverse=True):
            add(url)
        for key in ('data-lazy-src','data-src','data-original','src'):
            add(img.get(key))
    if sources:
        sources.sort(key=lambda u: bool(_DIM.search(urlsplit(u).path)))
        return GalleryURL(sources[0],sources[1:])


def gallery(soup,base,product=None):
    for selector in ('.nasa-single-product-main-image .easyzoom a[href]','.woocommerce-product-gallery__image','figure.image-item',
                     '.woocommerce-product-gallery img','.product-gallery img',
                     '.product-images.images img','.product-images img',
                     '.product .images img','.images img',
                     '.woocommerce-product-gallery a[href],.product-gallery a[href]'):
        found = {}
        nodes = soup.select(selector)
        # Some sliders prepend duplicate slides before the marked cover.
        cover = next((i for i,node in enumerate(nodes) if 'woocommerce-main-image' in node.get('class',[])), 0)
        if cover and len(nodes) > 1:
            nodes = nodes[cover:] + nodes[:cover]
        for el in nodes:
            if _excluded(el):
                continue
            url = _slot(el,base)
            if not url:
                continue
            key = photo_key(url)
            if key in found:
                old = found[key]
                variants = list(dict.fromkeys([str(old),*old.alternatives,str(url),*url.alternatives]))
                variants.sort(key=lambda u: bool(_DIM.search(urlsplit(u).path)))
                url = GalleryURL(variants[0],variants[1:])
            found[key] = url
        if found:
            return list(found.values())
    # Only consult metadata if there is no usable product gallery.
    raw = (product or {}).get('image') or []
    result = []
    for value in raw if isinstance(raw,list) else [raw]:
        if isinstance(value,dict):
            value = value.get('url') or value.get('contentUrl')
        if isinstance(value,str) and value and acceptable(urljoin(base,value)):
            result.append(urljoin(base,value))
    if result:
        return list(dict.fromkeys(result))
    for img in soup.select('main img.wp-post-image, .product img.wp-post-image'):
        if not _excluded(img) and not img.find_parent('li'):
            url = _slot(img,base)
            if url:
                return [url]
    og = soup.select_one('meta[property="og:image"][content]')
    if og and og.get('content'):
        url = urljoin(base,og['content'])
        if acceptable(url):
            return [url]
    return []
