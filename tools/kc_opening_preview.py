"""Preview the bank diagram or replace the old counter on a published Weekend clip."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from kc_layout import FOOTER_Y, OUT_W, OUT_H, reference_credit
from kc_opening import DURATION_TAG, render, run
from render_overlays_pillow import render_static_overlay

EXAMPLE = {
    "headline": "2,800 家银行如何联手反诈？",
    "phrases": ["几笔看似无关的转账，", "可能都流向了", "同一个账户。"],
    "labels": ["甲银行", "乙银行", "丙银行"],
    "detail": "比对收款人，找出跨行交易的联系。",
    "kind": "banks", "speaker": "纳斯达克 CEO · Adena Friedman",
    "credit": reference_credit("彭博社"), "source": "reviewed_copy",
}


FOCUS = {
    "headline": "消费者撑不住？先看支出结构",
    "phrases": ["支出总额还在增，", "可选消费占比却降，", "调整是不是已经发生？"],
    "labels": ["支出总额", "可选消费占比", "支出结构"],
    "detail": "总额增长与结构变化可能同时出现，需分开看。",
    "kind": "focus", "speaker": "Michelle Meyer",
    "credit": reference_credit("彭博社"), "source": "reviewed_copy",
}


def bank_interview(source, body):
    footer = body.with_name("footer.png")
    y = FOOTER_Y + 62
    overlay = render_static_overlay({"width": OUT_W, "height": OUT_H, "sourceCredit": "彭博社",
                                     "openingCredit": EXAMPLE["credit"], "referenceDomains": ["www.nasdaq.com"]})
    overlay.crop((0, y, OUT_W, OUT_H)).save(footer)
    run("ffmpeg", "-y", "-v", "error", "-i", source, "-i", footer, "-filter_complex",
        f"[0:v][1:v]overlay=0:{y}", "-c:v", "libx264", "-crf", "15", "-preset", "veryfast",
        "-c:a", "copy", body)


def preview(source: Path, out: Path, *, focus=False):
    out.mkdir(parents=True, exist_ok=True)
    body = out.parent / "interview.mp4"
    if focus:
        # Clip 3 already has the new footer. Its first interview frame is
        # a keyframe, so discard just the old opening without re-encoding.
        tag = run("ffprobe", "-v", "error", "-show_entries", "format_tags=comment",
                  "-of", "default=nk=1:nw=1", source).decode().strip()
        if not tag.startswith(DURATION_TAG):
            raise ValueError("Expected the published clip with its original opening duration")
        offset = float(tag.removeprefix(DURATION_TAG))
        run("ffmpeg", "-y", "-v", "error", "-ss", offset, "-i", source,
            "-map_metadata", "-1", "-c", "copy", body)
    else:
        bank_interview(source, body)
    receipt = render(body, out/"preview.mp4", FOCUS if focus else EXAMPLE, archived_fade=not focus)
    (out/"opening.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2)+"\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--focus", action="store_true")
    args = parser.parse_args()
    preview(args.source, args.out, focus=args.focus)
