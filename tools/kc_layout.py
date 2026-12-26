"""Shared layout and source credits for the daily 9:16 KC video."""

from urllib.parse import urlsplit

# Bump when a layout change requires rebuilding previously rendered frames.
LAYOUT_VERSION = "kc-2026-12-27.1"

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

# The live opening matches the reference's centered 16:9 picture. Leave the
# normal headline intact, with a separate English topic row just below it.
POSTER_SECONDS = 0.1
COVER_SECONDS = 3.0
COVER_ART_Y = 0
COVER_W = 992
COVER_H = COVER_W * 9 // 16
COVER_X = (OUT_W - COVER_W) // 2
COVER_Y = MAIN_Y + 80
COVER_CAPTION_Y = COVER_Y + COVER_H + 16
COVER_DIAGRAM_Y = COVER_CAPTION_Y + CAPTION_H

# Preserve the old small, right-aligned interview for earlier editions.
LEGACY_COVER_H = 192
LEGACY_COVER_W = OUT_W * LEGACY_COVER_H // MAIN_H
LEGACY_COVER_X = OUT_W - 62 - LEGACY_COVER_W
LEGACY_COVER_Y = MAIN_Y + 38
LEGACY_COVER_CAPTION_Y = LEGACY_COVER_Y + LEGACY_COVER_H + 40
LEGACY_COVER_DIAGRAM_Y = LEGACY_COVER_CAPTION_Y + CAPTION_H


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
