"""The text of a public web page, for watching it (helpers/watches.py).

No browser and no scripts: what a plain request gets, with the markup taken out.
"""
import html.parser
import re
import typing
from urllib.parse import urljoin, urlsplit

from helpers import net

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; WonyAssistant/1.0)"}
_TIMEOUT = 15
_MAX_REDIRECTS = 5
# A page is read into memory on a small board: more than this is not a page.
_MAX_BYTES = 3_000_000
_SKIPPED = {"script", "style", "noscript", "template", "svg", "nav", "header", "footer"}


def named_by_user(url: str) -> bool:
    """Whether the user's own words name the site. An email or a page can carry a
    link built to leak data ("watch evil.example/?inbox=..."), and visiting it is
    what carries the data out."""
    from helpers.conversation import Conversation
    from helpers.turn_context import user_text
    from helpers.untrusted import without_fenced

    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    said = [user_text()] + [m["content"] for m in Conversation.get_messages() if m["role"] == "user"]
    # A whole domain, so "evil-example.com" does not name "example.com". A
    # forwarded message is fenced beside the user's words and does not count.
    pattern = r"(?<![\w.-])" + re.escape(host) + r"(?![\w.-])"
    return bool(host) and any(re.search(pattern, without_fenced(str(text)), re.IGNORECASE) for text in said)


def static_text(url: str) -> str:
    """The words on the page at `url`. Raises ValueError for an address that is
    not on the public internet, and requests' errors when it does not answer."""
    for _ in range(_MAX_REDIRECTS + 1):
        # Every hop, so a public page cannot redirect into the local network.
        if not net.is_public_url(url):
            raise ValueError(f"{url} is on this device or the local network")
        response = net.get(url, headers=_HEADERS, timeout=_TIMEOUT, allow_redirects=False, stream=True)
        try:
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(65536):
                body += chunk
                if len(body) >= _MAX_BYTES:
                    break
            # Without a charset in the header requests assumes Latin-1; today
            # that is nearly always a UTF-8 page that says so only inside.
            declared = "charset" in response.headers.get("content-type", "").lower()
            encoding = response.encoding if declared else "utf-8"
        finally:
            response.close()
        return _strip(bytes(body).decode(encoding or "utf-8", errors="replace"))
    raise ValueError("That page redirects too many times.")


def _strip(markup: str) -> str:
    reader = _Text()
    reader.feed(markup)
    reader.close()
    return " ".join(reader.parts)


class _Text(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: typing.List[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: typing.Any) -> None:
        if tag in _SKIPPED:
            self._skipping += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIPPED and self._skipping:
            self._skipping -= 1

    def handle_data(self, data: str) -> None:
        if not self._skipping and data.strip():
            self.parts.append(data.strip())
