"""Automatic 16:9 preview pictures for the regular posts that have no picture of their own
(morning briefs and the weekly Gulf of Finland report). Made at build time, nothing to commit."""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from common import ROOT

W, H = 1280, 720
NAVY, PANEL, WHITE, GOLD, MUTED = (0, 20, 47), (14, 40, 76), (255, 255, 255), (205, 154, 89), (170, 190, 212)
FONTS = ROOT / "assets" / "fonts"


def serif(size):
    f = ImageFont.truetype(str(FONTS / "Lora-Variable.ttf"), size)
    f.set_variation_by_axes([700])
    return f


def sans(size):
    return ImageFont.truetype(str(FONTS / "Inter-SemiBold.otf"), size)


def _wrap(d, text, font, width):
    lines, line = [], ""
    for w in text.split():
        t = f"{line} {w}".strip()
        if line and d.textlength(t, font=font) > width:
            lines.append(line)
            line = w
        else:
            line = t
    return lines + [line]


def _base(label):
    img = Image.new("RGB", (W, H), NAVY)
    d = ImageDraw.Draw(img)
    logo = Image.open(ROOT / "assets" / "logo-square.png").convert("RGB")
    logo = logo.crop((0, 0, logo.width, int(logo.height * .9))).resize((84, 76), Image.LANCZOS)
    img.paste(logo, (72, 56))
    x = 168
    for part, col in (("BLACK ", WHITE), ("SEA ", GOLD), ("WAY", WHITE)):
        d.text((x, 94), part, font=serif(34), fill=col, anchor="lm")
        x += d.textlength(part, font=serif(34))
    d.text((W - 72, 94), label, font=sans(26), fill=GOLD, anchor="rm")
    d.line([(72, 158), (W - 72, 158)], fill=(48, 74, 110), width=2)
    return img, d


def cover(slug: str, title: str, summary: str, date: dt.date, out_dir: Path) -> str | None:
    """Draws the picture and returns its path on the site, or None if this post has no automatic picture."""
    if slug.startswith("morning-brief"):
        img, d = _base("MORNING BRIEF")
        d.text((72, 196), f"{date.day} {date:%B %Y}", font=sans(36), fill=GOLD)
        text = title.split(": ", 1)[-1]
        for size in (84, 76, 68, 60, 52, 46):
            lines = _wrap(d, text, serif(size), W - 144)
            if len(lines) * size * 1.22 <= H - 330:
                break
        for i, ln in enumerate(lines):
            d.text((72, 272 + i * size * 1.22), ln, font=serif(size), fill=WHITE)
    elif slug.startswith("gulf-of-finland-shadow-fleet-weekly"):
        a = re.search(r"(\d+) sanctioned ships tracked, (\d+) heading", title)
        b = re.search(r"followed (\d+)", summary)
        week = re.search(r"\(([^()]+)\)\s*$", title)
        if not (a and b):
            return None
        img, d = _base("WEEKLY REPORT")
        d.text((72, 196), "Gulf of Finland shadow fleet", font=serif(58), fill=WHITE)
        d.text((72, 280), week.group(1) if week else str(date), font=sans(34), fill=GOLD)
        for i, (n, t) in enumerate(((a.group(1), "sanctioned ships"), (a.group(2), "heading for\nRussian ports"),
                                    (b.group(1), "tankers and watchlisted\nships followed"))):
            x = 72 + i * 386
            d.rounded_rectangle([x, 370, x + 364, 640], 14, fill=PANEL)
            d.text((x + 28, 392), n, font=serif(104), fill=GOLD)
            d.multiline_text((x + 28, 540), t, font=sans(26), fill=MUTED, spacing=8)
    else:
        return None
    rel = f"assets/covers/{slug}.jpg"
    (out_dir / rel).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_dir / rel, quality=86)
    return rel
