"""Live cover below the existing headline, interview window and bilingual captions."""
from PIL import Image, ImageDraw

from kc_layout import COMMENT_Y, OUT_H, OUT_W
from render_overlays_pillow import BLACK, WHITE, YELLOW, get_font

COVER_FILE = "live_cover.png"


def render_cover(topic: str) -> Image.Image:
    """Replace only commentary and credits. Leave space below the type for player controls."""
    plate = Image.new("RGBA", (OUT_W, OUT_H - COMMENT_Y), BLACK)
    if not topic:
        return plate
    draw = ImageDraw.Draw(plate)
    # Match the actual bold headline face, including a custom preset. Measure the ink,
    # not a character count, so wide capitals and lower-case descenders fit equally.
    margin = 62
    width = OUT_W - 2 * margin
    font = get_font(116)
    if font.getlength(topic) > width:
        font = get_font(int(116 * width / font.getlength(topic)))
    left, top, right, bottom = font.getbbox(topic)
    x = (OUT_W - left - right) // 2
    y = 172 - (top + bottom) // 2
    first, space, rest = topic.partition(" ")
    draw.text((x, y), first, font=font, fill=YELLOW if rest else WHITE)
    if rest:
        draw.text((x + font.getlength(first + space), y), rest, font=font, fill=WHITE)
    draw.rectangle((OUT_W // 2 - 55, 55, OUT_W // 2 + 55, 60), fill=YELLOW)
    return plate
