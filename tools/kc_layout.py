"""Shared layout and source credits for the daily 9:16 KC video."""

from urllib.parse import urlsplit

# Bump when a layout change requires rebuilding previously rendered frames.
LAYOUT_VERSION = "kc-2026-12-22.2"

OUT_W = 1080
OUT_H = 1920
# Keep the top twelfth of the 9:16 frame black for phone camera cutouts.
TITLE_SAFE_TOP = OUT_H // 12
MAIN_Y = 420
PANEL_Y = MAIN_Y + 768
CAPTION_Y = PANEL_Y
COMMENT_Y = 1406
COMMENT_BODY_TOP = 58
FOOTER_Y = 1798

MAIN_H = PANEL_Y - MAIN_Y
CAPTION_W = COMMENT_W = OUT_W
CAPTION_H = COMMENT_Y - CAPTION_Y
COMMENT_H = FOOTER_Y - COMMENT_Y

# Keep the complete interview window at its original aspect ratio. All
# positions are even so 4:2:0 chroma stays aligned when the window expands.
COVER_SECONDS = 3.0
COVER_H = OUT_H // 3
COVER_W = OUT_W * COVER_H // MAIN_H
COVER_X = (OUT_W - COVER_W) // 2
COVER_CAPTION_Y = MAIN_Y + COVER_H
COVER_ART_Y = COVER_CAPTION_Y + CAPTION_H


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


def reference_credit(publisher: str) -> str:
    """Format the verified publisher for the small grey footer of the interview."""
    name = (publisher or "").strip()
    if name.casefold() in {"彭博社", "bloomberg"}:
        name = "彭博"
    return f"参考资料：{name}" if name else ""
