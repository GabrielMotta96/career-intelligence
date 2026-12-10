"""Treat all job content as untrusted: safe links and plain-text display only."""

from __future__ import annotations

import html
import re
from urllib.parse import urlsplit

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f​-‏‪-‮⁦-⁩]")
_TAGS = re.compile(r"<[^>]*>")
_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|>~$<])")


def safe_url(url: object) -> str | None:
    """Return the URL only if it is a well-formed http(s) URL with a host, else None."""
    if not isinstance(url, str) or len(url) > 2048:
        return None
    if _CONTROL.search(url) or any(c.isspace() for c in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    if parts.username or parts.password:
        return None
    return url


def clean_text(text: object, max_len: int = 20000) -> str:
    """Strip tags and control characters; unescape entities. Output is plain text."""
    if not isinstance(text, str):
        return ""
    text = _TAGS.sub(" ", text)
    text = html.unescape(text)
    text = _CONTROL.sub("", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()[:max_len]


def md_escape(text: object) -> str:
    """Escape markdown/HTML-significant characters for use inside Streamlit markdown."""
    return _MD_SPECIAL.sub(r"\\\1", clean_text(text, 500))
