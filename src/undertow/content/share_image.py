"""Share images: the pictures that go out with social posts and link previews. Pure drawing.

Each function takes plain data and returns PNG bytes; nothing here reads the database or the
network. Team logos are passed in already loaded (a missing one falls back to the team code in
a chip), so tests draw without any network. Drawn with Pillow in the brand's dark palette and
its two typefaces, which are bundled in `fonts/` (both under the SIL Open Font License).

Two shapes: a tall post image (4:5, what a phone feed shows largest) and a wide link-preview
image (1.91:1, what Facebook and others crop a shared link's picture to).
"""

import io
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).parent / "fonts"
POST = (1080, 1350)
WIDE = (1200, 630)

BG = "#0a1628"
SURFACE = "#132540"
BORDER = "#25405f"
TEXT = "#eaf3fc"
MUTED = "#9db4cc"
PRIMARY = "#2f9bff"
ACCENT = "#ff7a59"
POSITIVE = "#2ed3a0"
NEGATIVE = "#ff6b7a"
SITE = "undertowsports.com"

Logos = dict[str, Image.Image | None]


@lru_cache(maxsize=64)
def font(family: str, size: int, weight: int = 400) -> ImageFont.FreeTypeFont:
    """`family` is "head" (Sora) or "body" (Inter). Both files are variable fonts."""
    if family == "head":
        f = ImageFont.truetype(str(FONTS / "Sora.ttf"), size)
        f.set_variation_by_axes([weight])
    else:
        f = ImageFont.truetype(str(FONTS / "Inter.ttf"), size)
        f.set_variation_by_axes([min(max(size, 14), 32), weight])
    return f


def wrap(draw: ImageDraw.ImageDraw, text: str, f, width: int, max_lines: int = 0) -> list[str]:
    """Break `text` into lines no wider than `width`. Past `max_lines` the last line ends in an
    ellipsis, so a long sentence never runs off the picture."""
    lines: list[str] = []
    line = ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if line and draw.textlength(trial, font=f) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=f) > width:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        lines[-1] = last.rstrip(",.;:") + "…"
    return lines


def text_block(draw, xy, text, f, fill, width, gap=1.28, max_lines=0, anchor="la") -> int:
    """Draw wrapped text; returns the y just below it."""
    x, y = xy
    step = round(f.size * gap)
    for line in wrap(draw, text, f, width, max_lines):
        draw.text((x, y), line, font=f, fill=fill, anchor=anchor)
        y += step
    return y


def canvas(size: tuple[int, int]) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """The brand background: deep navy with a soft blue glow and the wave along the bottom."""
    w, h = size
    img = Image.new("RGB", size, BG)
    glow = Image.new("RGB", size, "#123a66")
    mask = Image.radial_gradient("L").resize((int(w * 1.6), int(h * 1.1)))
    fade = Image.new("L", size, 0)
    fade.paste(Image.eval(mask, lambda v: max(0, 150 - v)), (-int(w * 0.5), -int(h * 0.45)))
    img.paste(glow, (0, 0), fade)
    draw = ImageDraw.Draw(img, "RGBA")
    for depth, colour in ((0.070, (47, 155, 255, 46)), (0.045, (47, 155, 255, 80))):
        top = h - h * depth
        points = [(0, h)]
        for x in range(0, w + 8, 8):
            points.append((x, top + math.sin(x / w * math.tau * 1.5 + depth * 60) * h * 0.012))
        points.append((w, h))
        draw.polygon(points, fill=colour)
    return img, draw


def wordmark(draw, x: int, y: int, size: int = 40, anchor: str = "l") -> None:
    """ "undertow" with the brand's two-tone split, and the site address after it."""
    f = font("head", size, 700)
    under, tow = draw.textlength("under", font=f), draw.textlength("tow", font=f)
    site = font("body", round(size * 0.6), 500)
    total = under + tow + size * 0.45 + draw.textlength(SITE, font=site)
    if anchor == "r":
        x = x - total
    draw.text((x, y), "under", font=f, fill=TEXT, anchor="ls")
    draw.text((x + under, y), "tow", font=f, fill=PRIMARY, anchor="ls")
    draw.text((x + under + tow + size * 0.45, y), SITE, font=site, fill=MUTED, anchor="ls")


def mark(img: Image.Image, draw, logos: Logos, code: str, box: tuple[int, int, int]) -> None:
    """A team logo fitted in a square at (x, y, size), or the team code in a chip."""
    x, y, size = box
    logo = logos.get(code)
    if logo is None:
        draw.rounded_rectangle((x, y, x + size, y + size), size // 5, fill=SURFACE, outline=BORDER)
        f = font("head", max(14, round(size * 0.3)), 700)
        draw.text((x + size / 2, y + size / 2), code, font=f, fill=TEXT, anchor="mm")
        return
    fitted = logo.copy()
    fitted.thumbnail((size, size), Image.LANCZOS)
    at = (x + (size - fitted.width) // 2, y + (size - fitted.height) // 2)
    img.paste(fitted, at, fitted if fitted.mode == "RGBA" else None)


def png(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def header(draw, kicker: str, title: str, width: int, top: int = 84, pad: int = 72) -> int:
    draw.text((pad, top), kicker.upper(), font=font("body", 28, 700), fill=ACCENT, anchor="ls")
    return text_block(
        draw, (pad, top + 26), title, font("head", 68, 700), TEXT, width - 2 * pad, 1.14, 2
    )


# ---- a night of games ----


@dataclass(frozen=True)
class GameLine:
    away_code: str
    away_name: str
    away_goals: int
    home_code: str
    home_name: str
    home_goals: int
    tag: str  # "", "OT" or "SO"
    story: str  # the game's top storyline, may be empty
    more: tuple[str, ...] = ()  # the next storylines, shown when the game has a picture alone


def night_image(day: str, games: list[GameLine], logos: Logos) -> bytes:
    """Scores from one night. Up to four games; a fifth is named in a line underneath. One game
    gets its top three storylines, two get one each, and a busier night is scores only: a
    sentence cut short to fit says less than no sentence."""
    w, h = POST
    img, draw = canvas(POST)
    extra = len(games) - 4
    games = games[:4]
    title = "Last night in the PWHL" if len(games) > 1 else "PWHL game in review"
    y = header(draw, day, title, w) + 30
    pad = 72
    big = len(games) <= 2
    tight = len(games) >= 4
    logo = 110 if big else (62 if extra > 0 else 72) if tight else 96
    top_pad, between = (22, 8) if tight else (34, 14)
    rows_h = top_pad + 2 * logo + between + (22 if tight else 30)
    story_font = font("body", 31 if len(games) == 1 else 29, 400)
    for g in games:
        stories = [s for s in ((g.story, *g.more) if len(games) == 1 else (g.story,)) if s]
        if not big:
            stories = []
        width = w - 2 * pad - 66
        wrapped = [wrap(draw, s, story_font, width - (34 if len(stories) > 1 else 0), 4)
                   for s in stories]  # fmt: skip
        step = round(story_font.size * 1.3)
        story_h = sum(len(lines) * step + 18 for lines in wrapped)
        card_h = rows_h + (story_h + 12 if wrapped else 0)
        draw.rounded_rectangle((pad, y, w - pad, y + card_h), 28, fill=SURFACE, outline=BORDER)
        away_won = g.away_goals > g.home_goals
        for i, (code, name, goals, won) in enumerate(
            ((g.away_code, g.away_name, g.away_goals, away_won),
             (g.home_code, g.home_name, g.home_goals, not away_won))
        ):  # fmt: skip
            top = y + top_pad + i * (logo + between)
            mark(img, draw, logos, code, (pad + 30, top, logo))
            colour = TEXT if won else MUTED
            name_font = font("head", 46 if big else 36 if tight else 42, 700 if won else 500)
            name_x = pad + 30 + logo + 26
            draw.text((name_x, top + logo / 2), name, font=name_font, fill=colour, anchor="lm")
            if won and g.tag:
                draw.text(
                    (name_x + draw.textlength(name, font=name_font) + 18, top + logo / 2 + 4),
                    g.tag, font=font("body", 24, 700), fill=ACCENT, anchor="lm",
                )  # fmt: skip
            draw.text(
                (w - pad - 36, top + logo / 2), str(goals),
                font=font("head", 76 if big else 52 if tight else 64, 700),
                fill=colour, anchor="rm",
            )  # fmt: skip
        line_y = y + rows_h - 6
        for lines in wrapped:
            x = pad + 30
            if len(wrapped) > 1:
                draw.ellipse((x + 2, line_y + 14, x + 14, line_y + 26), fill=PRIMARY)
                x += 34
            for line in lines:
                draw.text((x, line_y), line, font=story_font, fill=TEXT)
                line_y += step
            line_y += 18
        y += card_h + (20 if tight else 24)
    if extra > 0:
        more = f"Plus {extra} more {'game' if extra == 1 else 'games'} at {SITE}/pwhl/games"
        draw.text((pad, y + 6), more, font=font("body", 28, 500), fill=MUTED)
    wordmark(draw, pad, h - 132)
    return png(img)


# ---- playoff race ----


@dataclass(frozen=True)
class RaceLine:
    code: str
    name: str
    pct: int
    change: int | None  # in points since the last update


def race_image(
    stamp: str, conferences: list[tuple[str, list[RaceLine]]], spots: int, logos: Logos
) -> bytes:
    """Each conference's teams with their chance of making the playoffs."""
    w, h = POST
    img, draw = canvas(POST)
    pad = 72
    y = header(draw, "Playoff race", "Who's on track?", w)
    draw.text((pad, y + 2), stamp, font=font("body", 28, 400), fill=MUTED)
    y += 70
    rows = sum(len(teams) for _, teams in conferences)
    row_h = min(76, (h - 240 - y - 72 * len(conferences)) // max(rows, 1))
    bar_x, bar_w = pad + 330, w - pad - 150 - (pad + 330)
    for index, (name, teams) in enumerate(conferences):
        colour = PRIMARY if index % 2 == 0 else ACCENT
        draw.text((pad, y + 30), name.upper(), font=font("body", 25, 700), fill=colour, anchor="ls")
        draw.line((pad, y + 44, w - pad, y + 44), fill=BORDER, width=2)
        y += 62
        for place, t in enumerate(teams, start=1):
            mid = y + row_h / 2 - 6
            size = row_h - 22
            mark(img, draw, logos, t.code, (pad, round(mid - size / 2), size))
            draw.text(
                (pad + size + 20, mid), t.name, font=font("head", 32, 600), fill=TEXT, anchor="lm"
            )
            draw.rounded_rectangle((bar_x, mid - 9, bar_x + bar_w, mid + 9), 9, fill=SURFACE)
            fill_w = max(18, round(bar_w * t.pct / 100))
            draw.rounded_rectangle((bar_x, mid - 9, bar_x + fill_w, mid + 9), 9, fill=colour)
            draw.text(
                (w - pad, mid), f"{t.pct}%", font=font("head", 36, 700), fill=TEXT, anchor="rm"
            )
            if t.change:
                up = t.change > 0
                draw.text(
                    (w - pad - 112, mid + 1), f"{'▲' if up else '▼'}{abs(t.change)}",
                    font=font("body", 22, 700), fill=POSITIVE if up else NEGATIVE, anchor="rm",
                )  # fmt: skip
            if place == spots and place < len(teams):
                line_y = y + row_h - 6
                for x in range(pad, w - pad, 22):
                    draw.line((x, line_y, x + 12, line_y), fill=MUTED, width=2)
            y += row_h
        y += 10
    note = f"Top {spots} in each conference make it. Chances come from playing out the season."
    draw.text((pad, h - 214), note, font=font("body", 24, 400), fill=MUTED)
    wordmark(draw, pad, h - 132)
    return png(img)


# ---- a broken record ----


def record_image(
    code: str, value: int, unit: str, sentence: str, also: list[str], day: str, logos: Logos
) -> bytes:
    """One broken record, told big: the number, the sentence, and what else fell that night."""
    w, h = POST
    img, draw = canvas(POST)
    pad = 72
    draw.text((pad, 96), "NEW PWHL RECORD", font=font("body", 32, 700), fill=ACCENT, anchor="ls")
    draw.text((pad, 140), day, font=font("body", 28, 400), fill=MUTED, anchor="ls")
    mark(img, draw, logos, code, (w - pad - 150, 56, 150))
    number = font("head", 380, 700)
    draw.text((pad - 12, 560), str(value), font=number, fill=TEXT, anchor="ls")
    after = pad - 12 + draw.textlength(str(value), font=number) + 28
    draw.text((after, 560), unit, font=font("head", 76, 600), fill=PRIMARY, anchor="ls")
    y = text_block(draw, (pad, 640), sentence, font("head", 44, 600), TEXT, w - 2 * pad, 1.3, 6)
    if also:
        y += 34
        draw.text((pad, y), "ALSO THAT NIGHT", font=font("body", 24, 700), fill=ACCENT)
        y += 46
        for line in also[:3]:
            draw.ellipse((pad + 2, y + 14, pad + 14, y + 26), fill=PRIMARY)
            y = text_block(
                draw, (pad + 34, y), line, font("body", 30, 400), TEXT, w - 2 * pad - 34, 1.3, 2
            )
            y += 8
    wordmark(draw, pad, h - 132)
    return png(img)


# ---- link previews ----


def wide_image(kicker: str, headline: str, sub: str = "", codes: tuple[str, ...] = (),
               logos: Logos | None = None) -> bytes:  # fmt: skip
    """The picture a shared link shows: a kicker, a headline, one line under it."""
    w, h = WIDE
    img, draw = canvas(WIDE)
    pad = 64
    logos = logos or {}
    right = w - pad
    for i, code in enumerate(reversed(codes[:2])):
        mark(img, draw, logos, code, (w - pad - 120 - i * 140, 52, 120))
        right = w - pad - 120 - i * 140 - 30
    draw.text((pad, 96), kicker.upper(), font=font("body", 28, 700), fill=ACCENT, anchor="ls")
    y = text_block(
        draw, (pad, 196 if codes else 130), headline, font("head", 68, 700), TEXT,
        w - 2 * pad, 1.14, 2 if sub else 3,
    )  # fmt: skip
    if sub:
        text_block(draw, (pad, y + 20), sub, font("body", 32, 400), MUTED, w - 2 * pad, 1.32, 3)
    wordmark(draw, pad, h - 78, 36)
    del right
    return png(img)
