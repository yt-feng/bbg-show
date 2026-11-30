"""Shared layout and source credits for the daily 9:16 KC video."""

from urllib.parse import urlsplit

OUT_W = 1080
OUT_H = 1920
TITLE_SAFE_TOP = 84
MAIN_Y = 248
PANEL_Y = 500
CAPTION_Y = PANEL_Y
COMMENT_Y = 806
FOOTER_Y = 1788

MAIN_H = PANEL_Y - MAIN_Y
CAPTION_W = COMMENT_W = OUT_W
CAPTION_H = COMMENT_Y - CAPTION_Y
COMMENT_H = FOOTER_Y - COMMENT_Y


def source_publisher(url: str | None) -> str:
    """Return a publication credit only for a known first-party source URL."""
    try:
        host = (urlsplit(url or "").hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    for domain, name in (
        ("bloomberg.com", "彭博社"),
        ("ark-invest.com", "ARK Invest"),
        ("cnn.com", "CNN"),
    ):
        if host == domain or host.endswith("." + domain):
            return name
    return ""
