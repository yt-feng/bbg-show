"""Rebuild only the archived Weekend preview's grey footer and prepend the approved opening."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from kc_layout import FOOTER_Y, OUT_W, OUT_H, reference_credit
from kc_opening import render, run
from render_overlays_pillow import render_static_overlay

EXAMPLE = {
    "headline": "2,800 家银行如何联手反诈？",
    "phrases": ["几笔看似无关的转账，", "可能都流向了", "同一个账户。"],
    "labels": ["甲银行", "乙银行", "丙银行"],
    "detail": "比对收款人，找出跨行交易的联系。",
    "kind": "banks", "series": "彭博周末", "speaker": "纳斯达克 CEO · Adena Friedman",
    "credit": reference_credit("彭博社"), "source": "reviewed_copy",
}


def preview(source: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    body = out.parent / "weekend-new-footer.mp4"
    footer = out.parent / "footer.png"
    y = FOOTER_Y + 62
    overlay = render_static_overlay({"width": OUT_W, "height": OUT_H, "sourceCredit": "彭博社",
                                     "openingCredit": EXAMPLE["credit"], "referenceDomains": ["www.nasdaq.com"]})
    overlay.crop((0, y, OUT_W, OUT_H)).save(footer)
    run("ffmpeg", "-y", "-v", "error", "-i", source, "-i", footer, "-filter_complex",
        f"[0:v][1:v]overlay=0:{y}", "-c:v", "libx264", "-crf", "15", "-preset", "veryfast",
        "-c:a", "copy", body)
    receipt = render(body, out/"preview.mp4", EXAMPLE, archived_fade=True)
    (out/"opening.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    preview(args.source, args.out)
