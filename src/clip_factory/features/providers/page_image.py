import re
from collections.abc import Callable
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

# Public stills only. YouTube and Twitch CDNs, never an arbitrary host from a page.
IMAGE_HOSTS = frozenset(
    {
        "i.ytimg.com",
        "i9.ytimg.com",
        "yt3.ggpht.com",
        "yt3.googleusercontent.com",
        "static-cdn.jtvnw.net",
    }
)
# Site-wide share images (Twitch's logo on every VOD page) say nothing about a recording.
GENERIC_IMAGE_PATHS = ("/ttv-static-metadata/",)
PAGE_BYTES = 262144
PAGE_TIMEOUT_SECONDS = 8
_OG_IMAGE = re.compile(
    r"""<meta[^>]+property=["']og:image["'][^>]+content=["']([^"']+)["']"""
    r"""|<meta[^>]+content=["']([^"']+)["'][^>]+property=["']og:image["']""",
    re.IGNORECASE,
)
Reader = Callable[[str], str]


def public_image(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    clean = value.replace("&amp;", "&").strip()
    if not clean.startswith("https://") or len(clean) > 2000:
        return None
    parsed = urlsplit(clean)
    if parsed.username or parsed.hostname not in IMAGE_HOSTS or not parsed.path:
        return None
    if any(generic in parsed.path for generic in GENERIC_IMAGE_PATHS):
        return None
    return clean


def metadata_image(data: dict[str, object]) -> str | None:
    found = public_image(data.get("thumbnail"))
    if found:
        return found
    thumbnails = data.get("thumbnails")
    if not isinstance(thumbnails, list):
        return None
    for entry in thumbnails:
        if isinstance(entry, dict):
            found = public_image(entry.get("url"))
            if found:
                return found
    return None


def _read_page(url: str) -> str:
    request = Request(url, headers={"User-Agent": "ClipFarm", "Accept": "text/html"})
    with urlopen(request, timeout=PAGE_TIMEOUT_SECONDS) as response:
        payload = bytes(response.read(PAGE_BYTES))
        return payload.decode("utf-8", "replace")


def page_image(url: str, read: Reader = _read_page) -> str | None:
    """The page's own preview image, when it is hosted on an allowed CDN."""
    try:
        html = read(url)
    except (OSError, URLError, ValueError, TimeoutError):
        return None
    match = _OG_IMAGE.search(html)
    if match is None:
        return None
    return public_image(match.group(1) or match.group(2))
