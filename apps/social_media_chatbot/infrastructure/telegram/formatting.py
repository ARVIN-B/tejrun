import html
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit


_IMAGE_LINK = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MARKDOWN_LINK = re.compile(r"(?<!!)\[([^\]\n]+)\]\((https?://[^\s)]+)\)", re.IGNORECASE)
_RAW_URL = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)
_PHONE_LIKE = re.compile(
    r"(?<![\w])\+?[0-9۰-۹٠-٩][0-9۰-۹٠-٩ \t().-]{5,}[0-9۰-۹٠-٩](?![\w])"
)
_TAG = re.compile(r"</?(?:b|strong|i|em|u|s|strike|code|pre|a|blockquote|tg-spoiler)\b[^>]*>", re.IGNORECASE)
_ASSET_DOMAINS = {"fonts.gstatic.com", "gstatic.com", "googleapis.com"}
_LRM = "\u200e"


class _PlainTextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"br", "p", "div", "li", "blockquote"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"p", "div", "li", "blockquote"}:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def _valid_http_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return (
        parsed.scheme.casefold() in {"http", "https"}
        and bool(parsed.hostname)
        and not parsed.username
        and not parsed.password
    )


def _is_asset_url(value: str) -> bool:
    try:
        hostname = (urlsplit(value).hostname or "").casefold()
    except ValueError:
        return False
    return any(hostname == domain or hostname.endswith("." + domain) for domain in _ASSET_DOMAINS)


def _trim_url_punctuation(value: str) -> tuple[str, str]:
    url = value
    suffix = ""
    while url and url[-1] in ".,!?:;،؛)]}»":
        suffix = url[-1] + suffix
        url = url[:-1]
    return url, suffix


def render_telegram_response(response: str) -> tuple[str, str]:
    """Return safe Telegram HTML and a plain-text fallback with bidi isolation."""
    text = _IMAGE_LINK.sub("", response or "")
    tokens: list[tuple[str, str, str]] = []

    def add_link(label: str, url: str) -> str:
        url, suffix = _trim_url_punctuation(url)
        if _is_asset_url(url):
            return label + suffix
        if not _valid_http_url(url):
            return label + suffix
        token = f"\x00SOCIAL_LINK_{len(tokens)}\x00"
        tokens.append(("link", label, url))
        return token + suffix

    text = _MARKDOWN_LINK.sub(lambda match: add_link(match.group(1), match.group(2)), text)

    def add_raw_url(match):
        url, suffix = _trim_url_punctuation(match.group(0))
        return add_link(url, url) + suffix

    text = _RAW_URL.sub(add_raw_url, text)
    text = _TAG.sub("", text)
    parser = _PlainTextExtractor()
    try:
        parser.feed(text)
        text = "".join(parser.parts)
    except Exception:
        text = _TAG.sub("", text)

    # Remove common Markdown decoration if a model ignored the plain-text rule.
    text = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", text)
    text = re.sub(r"\*\*(.+?)\*\*|__(.+?)__", lambda m: m.group(1) or m.group(2), text)
    text = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", text)
    text = re.sub(r"(?<!`)`([^`\n]+)`(?!`)", r"\1", text)
    text = re.sub(r"(?m)^\s*[-*]\s+", "• ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    def isolate_phone(match):
        candidate = match.group(0)
        digit_count = sum(character.isdigit() for character in candidate)
        if not 7 <= digit_count <= 15:
            return candidate
        token = f"\x00SOCIAL_PHONE_{len(tokens)}\x00"
        tokens.append(("phone", candidate, ""))
        return token

    text = _PHONE_LIKE.sub(isolate_phone, text)
    plain_text = text
    html_text = html.escape(text, quote=False)

    for index, (kind, first, second) in enumerate(tokens):
        if kind == "link":
            placeholder = f"\x00SOCIAL_LINK_{index}\x00"
            plain_url = f"{_LRM}{second}{_LRM}"
            plain_value = f"{first}: {plain_url}" if first != second else plain_url
            visible_label = (
                f"{_LRM}{html.escape(first, quote=False)}{_LRM}"
                if first == second
                else html.escape(first, quote=False)
            )
            html_value = f'<a href="{html.escape(second, quote=True)}">{visible_label}</a>'
        else:
            placeholder = f"\x00SOCIAL_PHONE_{index}\x00"
            plain_value = f"{_LRM}{first}{_LRM}"
            html_value = plain_value
        plain_text = plain_text.replace(placeholder, plain_value)
        html_text = html_text.replace(placeholder, html_value)

    return html_text, plain_text
