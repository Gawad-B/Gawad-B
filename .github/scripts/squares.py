#!/usr/bin/env python3
"""Generate animated, navy "contribution square" SVGs for a GitHub profile README.

Run from the repo root:  python .github/scripts/squares.py
Writes dist/<name>-dark.svg and dist/<name>-light.svg.

Env: GH_USER (default Gawad-B), GITHUB_TOKEN (optional; placeholders are used without it). The Actions
token cannot see private work, so "commits" adds restrictedContributionsCount (private contributions the
owner shows); with a PAT that count is 0 and the commit figure is exact.
With GITHUB_TOKEN set, a failed fetch exits non-zero before anything is written, so CI keeps the
previous images instead of publishing placeholder numbers as real ones.
Only dependency beyond the stdlib: Pillow.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import math
import os
import random
import sys
import textwrap
import urllib.request
from xml.sax.saxutils import escape

USER = os.environ.get("GH_USER", "Gawad-B")
OUT = "dist"
W = 880
CYCLE = 12  # seconds per build/hold/clear loop
FONT = "'JetBrains Mono', ui-monospace, SFMono-Regular, Menlo, Consolas, monospace"

# ramp[0] weakest ... ramp[4] strongest/highlight; ramp[5] is an extra step used by the portrait
# "langs": one clearly distinct swatch per language, alternating light/dark so neighbours separate
PALETTE = {
    "dark": {
        "empty": "#0f1a33",
        "ramp": ["#13285a", "#1a3a80", "#2350b0", "#3d6fe0", "#7fa6ff", "#c4d6ff"],
        "langs": ["#7fa6ff", "#1e3c8c", "#c4d6ff", "#3d6fe0", "#6b7fa8", "#8c8ff0"],
        "text": "#c9d6f2",
        "dim": "#6b7fa8",
        "accent": "#7fa6ff",
        "tile": "#13285a",
        "tile_text": "#7fa6ff",
        "line": "#1a3a80",
    },
    "light": {
        "empty": "#e8eef9",
        "ramp": ["#bcd0f5", "#7da0e6", "#3d6fd0", "#1f4aa8", "#0b2a6b", "#061638"],
        "langs": ["#1f4aa8", "#a9c1f0", "#0b2a6b", "#5a85de", "#8a96b0", "#5459c8"],
        "text": "#0b1f4d",
        "dim": "#5a6b8f",
        "accent": "#0b2a6b",
        "tile": "#bcd0f5",
        "tile_text": "#0b2a6b",
        "line": "#bcd0f5",
    },
}

SECTIONS = ["hero", "about", "stack", "stats", "streak", "footer"]
PROJECTS = [
    ("quizzy", "Quizzy",
     "Exam-prep platform for EST/SAT students with classrooms, gradebook and a Gemini RAG question pipeline.",
     ["React", "TypeScript", "Postgres", "Gemini"], "live"),
    ("dacode", "DaCode",
     "GPU-rendered code editor: tree-sitter, LSP, splits, Vim grammar, ~7 µs keystrokes.",
     ["Rust", "wgpu", "tree-sitter"], "live"),
    ("labora", "Labora",
     "Laboratory Information System: sample intake, test workflows, results & reporting.",
     ["React", "Node", "Postgres"], "live"),
    ("cardioscreen", "CardioScreen",
     "Cardiology screening with ML-backed CVD risk assessment and an audit trail.",
     ["FastAPI", "scikit-learn", "Postgres"], "live"),
    ("diffusion", "Latent Diffusion",
     "Synthetic medical image generation with latent diffusion models.",
     ["PyTorch", "Diffusers"], "research"),
]

ABOUT = [
    "shipping Quizzy, DaCode and Labora · open to internships & new-grad roles",
    "built DaCode: a GPU-rendered code editor in Rust (~7 µs per keystroke)",
    "shipped CardioScreen: ML-backed cardiology screening",
    "training latent diffusion models for medical imaging",
    "VP & Teaching Assistant, E-JUST CS Club",
    "init: CS undergrad @ E-JUST '27, Alexandria",
]

STACK = [("Python", "Py"), ("TypeScript", "TS"), ("JavaScript", "JS"), ("C++", "C++"), ("Rust", "Rs"),
         ("SQL", "SQL"), ("React", "Re"), ("Next.js", "Nx"), ("Tailwind", "Tw"), ("Node.js", "Nd"),
         ("Express", "Ex"), ("FastAPI", "FA"), ("PostgreSQL", "PG"), ("Redis", "Rd"), ("PyTorch", "PT"),
         ("scikit-learn", "SK"), ("HuggingFace", "HF"), ("Docker", "Dk"), ("Linux", "Lx"), ("Git", "Git")]

# 5x7 bitmap font (only the glyphs the name needs)
GLYPHS = {
    "G": [".####", "#....", "#....", "#.###", "#...#", "#...#", ".####"],
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
}

CSS = (
    ".p{animation:pop %ds ease-out infinite both;transform-box:fill-box;transform-origin:center}"
    ".t{animation:fade %ds ease-out infinite both}"
    "@keyframes pop{0%%{opacity:0;transform:scale(.3)}6%%{opacity:1;transform:scale(1.12)}9%%{opacity:1;transform:scale(1)}"
    "82%%{opacity:1;transform:scale(1)}92%%,100%%{opacity:0;transform:scale(.3)}}"
    "@keyframes fade{0%%{opacity:0}7%%{opacity:1}82%%{opacity:1}92%%,100%%{opacity:0}}"
    % (CYCLE, CYCLE)
    + "".join(".d%d{animation-delay:%.2fs}" % (i, i * 0.07) for i in range(40))
    + "@media (prefers-reduced-motion: reduce){*{animation:none !important;opacity:1 !important}}"
)


# ----------------------------------------------------------------------------- helpers
def f(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def bucket(frac: float) -> int:
    return max(0, min(39, int(frac * 40)))


def num(n: int) -> str:
    return f"{n:,}"


def days(n: int) -> str:
    return " day" if n == 1 else " days"


def short_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:7]


class FetchError(Exception):
    """The GitHub API call failed or returned no usable user data."""


class Canvas:
    """Collects SVG elements for one section in one colour mode."""

    def __init__(self, pal: dict, width: int = W):
        self.pal, self.w, self.parts = pal, width, []

    def sq(self, x, y, size, color, d=0, rx=None, extra=""):
        rx = size * 0.22 if rx is None else rx
        self.parts.append(
            f'<rect class="p d{d}" x="{f(x)}" y="{f(y)}" width="{f(size)}" height="{f(size)}" '
            f'rx="{f(rx)}" fill="{color}"{extra}/>')

    def raw(self, s):  # static, non-animated element
        self.parts.append(s)

    def text(self, x, y, content, size=13, color=None, d=0, weight=None, anchor=None):
        color = color or self.pal["text"]
        if isinstance(content, str):
            inner = escape(content)
        else:  # list of (text, color, weight)
            inner = "".join(
                f'<tspan fill="{c or color}"' + (f' font-weight="{wt}"' if wt else "") + f">{escape(t)}</tspan>"
                for t, c, wt in content)
        attrs = f'class="t d{d}" x="{f(x)}" y="{f(y)}" font-size="{size}" fill="{color}"'
        if weight:
            attrs += f' font-weight="{weight}"'
        if anchor:
            attrs += f' text-anchor="{anchor}"'
        self.parts.append(f"<text {attrs}>{inner}</text>")

    def header(self, y, word, cmd, extra=None, d=0):
        p = self.pal
        self.sq(20, y - 11, 12, p["accent"], d)
        self.text(40, y, word, 17, p["text"], d, "bold")
        x = 40 + len(word) * 10.2 + 14
        self.text(x, y, cmd, 13, p["dim"], d)
        if extra is not None:
            self.text(x + len(cmd) * 7.8 + 12, y, str(extra), 15, p["accent"], d, "bold")

    def render(self, h):
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {h}" width="{self.w}" '
                f'height="{h}" font-family="{escape(FONT, {chr(34): "&quot;"})}">'
                f"<style>{CSS}</style>{''.join(self.parts)}</svg>")


# ----------------------------------------------------------------------------- data
GQL = """
query($login:String!){ user(login:$login){
  contributionsCollection{ totalCommitContributions restrictedContributionsCount totalPullRequestContributions totalIssueContributions
    contributionCalendar{ totalContributions weeks{ contributionDays{ date contributionCount contributionLevel weekday } } } }
  repositories(ownerAffiliations:OWNER,isFork:false,first:100,orderBy:{field:STARGAZERS,direction:DESC}){
    totalCount nodes{ stargazerCount languages(first:10,orderBy:{field:SIZE,direction:DESC}){ edges{ size node{ name } } } } }
} }"""
LEVELS = {"NONE": 0, "FIRST_QUARTILE": 1, "SECOND_QUARTILE": 2, "THIRD_QUARTILE": 3, "FOURTH_QUARTILE": 4}


def placeholder_data() -> dict:
    rng = random.Random(7)
    today = dt.date.today()
    start = today - dt.timedelta(days=today.weekday() + 1 + 52 * 7)  # a Sunday, 53 columns
    weeks, day = [], start
    for _ in range(53):
        col = [None] * 7
        for r in range(7):
            if day <= today:
                lvl = rng.choice([0, 0, 0, 1, 1, 2, 3, 4]) if rng.random() > 0.2 else 0
                col[r] = (day.isoformat(), lvl, lvl * 2)
            day += dt.timedelta(days=1)
        weeks.append(col)
    return {"commits": 842, "prs": 37, "issues": 12, "stars": 48, "repos": 31, "weeks": weeks,
            "langs": [("TypeScript", 380), ("Python", 240), ("Rust", 140), ("C++", 100), ("JavaScript", 80), ("SQL", 60)],
            "live": False}


def fetch_data() -> dict:
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("warning: GITHUB_TOKEN not set, using placeholder numbers", file=sys.stderr)
        return placeholder_data()
    try:
        req = urllib.request.Request(
            "https://api.github.com/graphql",
            data=json.dumps({"query": GQL, "variables": {"login": USER}}).encode(),
            headers={"Authorization": f"bearer {token}", "Content-Type": "application/json",
                     "User-Agent": "squares-readme"})
        with urllib.request.urlopen(req, timeout=30) as r:
            payload = json.load(r)
        errors = payload.get("errors") or []
        if errors:
            raise FetchError("; ".join(str(e.get("message", e)) for e in errors)[:300])
        u = (payload.get("data") or {}).get("user")
        if u is None:
            raise FetchError(f"no user data for {USER!r}")
        cc = u["contributionsCollection"]
        weeks = []
        for wk in cc["contributionCalendar"]["weeks"]:
            col = [None] * 7
            for d in wk["contributionDays"]:
                col[d["weekday"]] = (d["date"], LEVELS.get(d["contributionLevel"], 0), d["contributionCount"])
            weeks.append(col)
        langs: dict[str, int] = {}
        stars = 0
        for repo in u["repositories"]["nodes"]:
            stars += repo["stargazerCount"]
            for e in repo["languages"]["edges"]:
                langs[e["node"]["name"]] = langs.get(e["node"]["name"], 0) + e["size"]
        top = sorted(langs.items(), key=lambda kv: -kv[1])[:6]  # may be empty: drawn as "no data"
        return {"commits": cc["totalCommitContributions"] + (cc.get("restrictedContributionsCount") or 0), "prs": cc["totalPullRequestContributions"],
                "issues": cc["totalIssueContributions"], "stars": stars,
                "repos": u["repositories"]["totalCount"], "weeks": weeks, "langs": top, "live": True}
    except Exception as exc:  # network, auth, schema, GraphQL errors
        # Never publish placeholders as real data: fail before writing so CI keeps yesterday's images.
        # The message never includes the token (it only lives in the request headers).
        print(f"error: GitHub API failed ({type(exc).__name__}: {exc}); nothing written", file=sys.stderr)
        sys.exit(1)


def streaks(weeks) -> tuple[int, int]:
    days = [c[1] > 0 for col in weeks for c in col if c is not None]
    longest = run = 0
    for a in days:
        run = run + 1 if a else 0
        longest = max(longest, run)
    cur, i = 0, len(days) - 1
    if i >= 0 and not days[i]:
        i -= 1  # today may not have contributions yet
    while i >= 0 and days[i]:
        cur += 1
        i -= 1
    return cur, longest


AV = 48  # portrait grid size (AV x AV cells)
BG_FALLBACK = (0x29, 0x29, 0x2b)  # the photo's studio grey, used when the avatar cannot be fetched


def fetch_avatar():
    """Return {"gray": AV x AV luminance (sharpened), "soft": same, unsharpened, "bg": (r, g, b)}, or None."""
    try:
        from PIL import Image, ImageFilter
        req = urllib.request.Request(f"https://github.com/{USER}.png?size=400", headers={"User-Agent": "squares-readme"})
        with urllib.request.urlopen(req, timeout=20) as r:
            img = Image.open(io.BytesIO(r.read())).convert("RGB")
        s = min(img.size)
        l, t = (img.width - s) // 2, (img.height - s) // 2
        small = img.crop((l, t, l + s, t + s)).resize((AV, AV), Image.LANCZOS)
        # background grey: median of the top strip and side columns of the downscaled photo (the bottom is hoodie)
        edge = [small.getpixel((c, r)) for r in range(AV) for c in range(AV) if r < 4 or c < 3 or c >= AV - 3]
        bg = tuple(sorted(p[i] for p in edge)[len(edge) // 2] for i in range(3))
        grey = small.convert("L")
        # sharpen after downscaling so thin dark features (glasses, brows) survive
        sharp = grey.filter(ImageFilter.UnsharpMask(radius=1.2, percent=120, threshold=0))

        def rows(im):
            px = im.tobytes()  # mode "L": one byte per pixel; avoids the deprecated getdata()
            return [list(px[r * AV:(r + 1) * AV]) for r in range(AV)]
        return {"gray": rows(sharp), "soft": rows(grey), "bg": bg}
    except Exception as exc:
        print(f"warning: avatar unavailable ({type(exc).__name__}), drawing a pixel pattern", file=sys.stderr)
        return None


def fallback_avatar():
    rng = random.Random(3)
    g = [[0] * AV for _ in range(AV)]
    h = (AV - 1) / 2
    for r in range(AV):
        for c in range(AV // 2):
            d = math.hypot(r - h, c - h)
            v = 0 if d > h else int(255 * (1 - d / h) * (0.5 + rng.random() / 2))
            g[r][c] = g[r][AV - 1 - c] = v
    bg = list(BG_FALLBACK)
    soft = [[BG_FALLBACK[0]] * AV for _ in range(AV)]
    return {"gray": g, "soft": soft, "bg": tuple(bg)}


def bust_mask(x: float, y: float) -> float:
    """Head-and-shoulders mask in unit coords: 1 = core of the subject, ramping to 0 just outside it."""
    head = math.hypot((x - 0.53) / 0.23, (y - 0.40) / 0.30)
    # shoulders and hoodie: start under the chin and widen to the full frame width at the bottom
    body = abs(x - 0.5) / (0.17 + max(0.0, y - 0.64) * 2.4) if y > 0.64 else 9.0
    d = min(head, body)
    return 1.0 if d < 0.6 else max(0.0, (1.15 - d) / 0.55)


def mix(a, b, t: float):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def hex_rgb(h: str):
    return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))


def portrait_colors(av):
    """AV x AV list of (r, g, b, alpha) cells for the subject only; alpha 0 marks background (not drawn).

    A cell is subject when it sits in the core of bust_mask, or when it differs clearly from the studio grey
    and lies within reach of the mask. Colours are the navy ramp; the transition band gets partial alpha.
    """
    gray, soft, bg = av["gray"], av["soft"], av["bg"]
    n = len(gray)
    pal = PALETTE["dark"]  # the photo looks the same in both modes
    stops = [hex_rgb(pal["empty"])] + [hex_rgb(c) for c in pal["ramp"]]
    bg_l = 0.299 * bg[0] + 0.587 * bg[1] + 0.114 * bg[2]
    alpha = []
    for r in range(n):
        row = []
        for c in range(n):
            m = bust_mask((c + 0.5) / n, (r + 0.5) / n)
            unlike = min(1.0, max(0.0, (abs(soft[r][c] - bg_l) - 6) / 8))  # 0 = grey, 1 = clearly not grey
            row.append(max(min(1.0, max(0.0, m - 0.5) * 3), unlike * min(1.0, m * 3)))
        alpha.append(row)
    # one 3x3 majority pass on the subject mask removes single stray cells and single holes
    sub = [[a >= 0.5 for a in row] for row in alpha]
    for r in range(n):
        for c in range(n):
            votes = sum(sub[rr][cc] for rr in range(max(0, r - 1), min(n, r + 2))
                        for cc in range(max(0, c - 1), min(n, c + 2)))
            keep = votes >= 5
            if keep != sub[r][c]:
                alpha[r][c] = max(alpha[r][c], 0.5) if keep else 0.0
            elif not keep and votes < 3:
                alpha[r][c] = 0.0  # faint cell with almost no subject around it
    cells = [(r, c) for r in range(n) for c in range(n) if alpha[r][c] >= 0.5]
    inside = sorted(gray[r][c] for r, c in cells) or [0, 255]
    lo, hi = inside[int(len(inside) * 0.30)], inside[int(len(inside) * 0.93)]
    span = max(1, hi - lo)
    out = []
    for r in range(n):
        row = []
        for c in range(n):
            # never darker than ramp[0] (stop 1) so the hoodie and hair still read on a dark page
            t = 1 + min(1.0, max(0.0, (gray[r][c] - lo) / span)) * (len(stops) - 2)
            i = min(len(stops) - 2, int(t))
            row.append(mix(stops[i], stops[i + 1], t - i) + (alpha[r][c],))
        out.append(row)
    return out


def rgb_hex(c) -> str:
    return "#%02x%02x%02x" % tuple(int(round(min(255, max(0, v)))) for v in c)


# ----------------------------------------------------------------------------- sections
def sec_hero(cv: Canvas, data) -> int:
    p, ramp = cv.pal, cv.pal["ramp"]
    av = data["avatar"] or fallback_avatar()
    colors = portrait_colors(av)
    n = len(colors)
    cell, ax, ay = 240 / n, 14, 20
    for r in range(n):
        for c in range(n):
            *rgb, a = colors[r][c]
            if a < 0.15:
                continue
            fo = "" if a >= 0.95 else f' fill-opacity="{a:.2f}"'
            cv.sq(ax + c * cell, ay + r * cell, cell - 1.2, rgb_hex(rgb), bucket(c / n * 0.5 + r / n * 0.2),
                  rx=cell * 0.18, extra=fo)
    nx, ny, ncell, rng = 300, 36, 16, random.Random(11)
    word = "GAWAD"
    total_w = len(word) * 6 * ncell
    for i, ch in enumerate(word):
        for r, row in enumerate(GLYPHS.get(ch, [])):
            for c, bit in enumerate(row):
                if bit == "#":
                    x = nx + (i * 6 + c) * ncell
                    cv.sq(x, ny + r * ncell, ncell - 2, ramp[rng.choice([2, 3, 3, 4, 4, 4])],
                          bucket(0.2 + 0.6 * (x - nx) / total_w + r * 0.01), rx=3)
    cv.text(nx, 190, "Full-stack engineer · ML practitioner", 18, p["text"], bucket(0.85), "bold")
    cv.sq(nx, 207, 9, p["accent"], bucket(0.9))
    cv.text(nx + 16, 216, "Alexandria, Egypt", 14, p["dim"], bucket(0.9))
    return 280


def sec_about(cv: Canvas, data) -> int:
    p = cv.pal
    cv.header(30, "about", "git log --graph")
    y0, gap = 72, 44
    n = len(ABOUT)
    for i, msg in enumerate(ABOUT):
        y = y0 + i * gap
        d = bucket(0.1 + 0.6 * i / n)
        cv.sq(24, y - 11, 14, p["accent"] if i == 0 else p["ramp"][3], d, rx=4)
        if i < n - 1:
            for k in range(1, 4):
                cv.sq(29, y - 11 + 14 + (gap - 14) * k / 4 - 2, 4, p["ramp"][1], d)
        spans = [(short_hash(msg) + " ", p["ramp"][3] if p is PALETTE["dark"] else p["ramp"][2], None)]
        if i == 0:
            spans.append(("(HEAD → main) ", p["accent"], "bold"))
        spans.append((msg, p["text"], None))
        cv.text(52, y, spans, 13, p["text"], d)
    return y0 + n * gap - 10


def sec_stack(cv: Canvas, data) -> int:
    p = cv.pal
    cv.header(30, "stack", "ls ~/stack | wc -l", len(STACK))
    pitch, size, x0, y0 = 84, 56, 24, 56
    for i, (name, mono) in enumerate(STACK):
        r, c = divmod(i, 10)
        x, y = x0 + c * pitch, y0 + r * 96
        d = bucket((c + r * 0.5) / 11 * 0.8)
        cv.sq(x, y, size, p["tile"], d, rx=10)
        cv.text(x + size / 2, y + 35, mono, 20 if len(mono) < 3 else 16, p["tile_text"], d, "bold", "middle")
        cv.text(x + size / 2, y + size + 16, name, 10 if len(name) < 10 else 9, p["dim"], d, None, "middle")
    return y0 + 96 + size + 46  # room below the name labels before the next section


def sec_stats(cv: Canvas, data) -> int:
    p, ramp = cv.pal, cv.pal["ramp"]
    cv.header(30, "stats", "gh api user --jq '.stats'")
    items = [("commits", data["commits"]), ("PRs", data["prs"]), ("issues", data["issues"]),
             ("stars", data["stars"]), ("repos", data["repos"])]
    mx = max(1, max(v for _, v in items))
    base, rowp, sz, maxrows = 330, 20, 18, 11
    for i, (label, v) in enumerate(items):
        x = 24 + i * 92
        rows = 1 if v <= 0 else max(1, round(math.sqrt(v / mx) * maxrows))
        for r in range(rows):
            lvl = 1 + int(3 * r / max(1, maxrows - 1)) if r < rows - 1 else 4
            lvl = min(4, lvl)
            for c in range(3):
                cv.sq(x + c * 20, base - (r + 1) * rowp, sz, ramp[lvl], bucket(0.05 + i * 0.1 + r * 0.02))
        cv.text(x + 29, base - rows * rowp - 8, num(v), 15, p["text"], bucket(0.3 + i * 0.1), "bold", "middle")
        cv.text(x + 29, base + 20, label, 12, p["dim"], bucket(0.3 + i * 0.1), None, "middle")
    # language waffle
    langs = data["langs"]
    wx, wy = 520, 96
    cv.text(wx, 76, "languages", 13, p["dim"], bucket(0.4))
    if not langs:  # live data with no languages: an empty waffle, never made-up shares
        for idx in range(100):
            r, c = divmod(idx, 10)
            cv.sq(wx + c * 17, wy + (9 - r) * 17, 14, p["empty"], bucket(0.4 + (c + r) / 18 * 0.4))
        cv.text(706, wy + 14, "no language data", 12, p["dim"], bucket(0.6))
        return base + 44
    total = sum(s for _, s in langs) or 1
    raw = [s / total * 100 for _, s in langs]
    counts = [int(v) for v in raw]
    for j in sorted(range(len(raw)), key=lambda k: raw[k] - counts[k], reverse=True)[:100 - sum(counts)]:
        counts[j] += 1
    colors = p["langs"]
    seq = [k for k, n in enumerate(counts) for _ in range(n)]
    for idx, k in enumerate(seq):
        r, c = divmod(idx, 10)
        cv.sq(wx + c * 17, wy + (9 - r) * 17, 14, colors[k % len(colors)], bucket(0.4 + (c + r) / 18 * 0.4))
    for k, (name, size) in enumerate(langs):
        y = wy + 14 + k * 28
        label = name if len(name) <= 11 else name[:10].rstrip() + "…"  # keep clear of the % column
        cv.sq(706, y - 11, 12, colors[k % len(colors)], bucket(0.6 + k * 0.05))
        cv.text(724, y, label, 12, p["text"], bucket(0.6 + k * 0.05))
        cv.text(860, y, f"{raw[k]:.1f}%", 12, p["dim"], bucket(0.6 + k * 0.05), None, "end")
    return base + 44


def sec_streak(cv: Canvas, data) -> int:
    p, ramp = cv.pal, cv.pal["ramp"]
    weeks = data["weeks"]
    cur, longest = streaks(weeks)
    cv.header(30, "streak", "git log --since='1 year ago' | wc -l", num(sum(c[2] for col in weeks for c in col if c)))
    x0, y0, pitch, size = 40, 72, 12, 10
    last_m, last_x = None, -99
    for ci, col in enumerate(weeks):
        first = next((c for c in col if c), None)
        if first:
            m = int(first[0][5:7])
            if m != last_m and ci - last_x >= 3:
                cv.text(x0 + ci * pitch, y0 - 10, dt.date(2000, m, 1).strftime("%b"), 10, p["dim"], bucket(ci / 53 * 0.7))
                last_x = ci
            last_m = m
        for r, cell in enumerate(col):
            if cell is None:
                continue
            lvl = cell[1]
            cv.sq(x0 + ci * pitch, y0 + r * pitch, size, p["empty"] if lvl == 0 else ramp[lvl], bucket(ci / 53 * 0.8 + r * 0.004), rx=2.5)
    for r, lab in ((1, "Mon"), (3, "Wed"), (5, "Fri")):
        cv.text(x0 - 8, y0 + r * pitch + 9, lab, 9, p["dim"], 2, None, "end")
    ly = y0 + 7 * pitch + 18
    cv.text(x0 + 53 * pitch - 150, ly + 8, "less", 10, p["dim"], 20, None, "end")
    for k in range(5):
        cv.sq(x0 + 53 * pitch - 142 + k * 14, ly, 10, p["empty"] if k == 0 else ramp[k], 20, rx=2.5)
    cv.text(x0 + 53 * pitch - 68 + 6, ly + 8, "more", 10, p["dim"], 20)
    px = 720
    cv.text(px, 90, "current streak", 12, p["dim"], bucket(0.7))
    cv.text(px, 128, [(num(cur), p["accent"], "bold"), (days(cur), p["text"], None)], 30, p["text"], bucket(0.75))
    cv.text(px, 170, "longest streak", 12, p["dim"], bucket(0.8))
    cv.text(px, 208, [(num(longest), p["accent"], "bold"), (days(longest), p["text"], None)], 30, p["text"], bucket(0.85))
    return ly + 26 if ly + 26 > 230 else 230


def sec_footer(cv: Canvas, data) -> int:
    p, n = cv.pal, data["commits"]
    cv.text(20, 30, [("$ ", p["dim"], None), ("git push origin main", p["text"], "bold")], 16, p["text"], 0)
    cv.text(20, 58, f"Writing objects: 100% ({num(n)}/{num(n)}), done.", 13, p["dim"], 8)
    count = 60
    for i in range(count):
        cv.sq(20 + i * 14, 78, 11, p["ramp"][4] if i >= count - 3 else p["ramp"][min(3, 1 + i * 3 // count)],
              bucket(0.1 + 0.85 * i / count), rx=2.5)
    cv.text(20, 118, [("To github.com:", p["dim"], None), (f"{USER}/{USER}.git", p["text"], None),
                      ("   main -> main", p["accent"], None)], 12, p["dim"], bucket(0.95))
    return 134


def sec_project(cv: Canvas, spec) -> int:
    p = cv.pal
    _, title, desc, chips, tag = spec
    h, w = 156, 430
    cv.raw(f'<rect x="1" y="1" width="{w - 2}" height="{h - 2}" rx="12" fill="{p["empty"]}" '
           f'stroke="{p["line"]}" stroke-width="1.5" class="t d0"/>')
    cv.sq(20, 20, 16, p["accent"], 1, rx=4)
    cv.text(46, 34, title, 17, p["text"], 1, "bold")
    px = w - 20
    for label in (tag, "Public"):  # right-aligned pills, right to left
        pw = len(label) * 6.4 + 18
        px -= pw
        cv.raw(f'<rect class="t d2" x="{f(px)}" y="19" width="{f(pw)}" height="20" rx="10" fill="none" '
               f'stroke="{p["ramp"][2] if p is PALETTE["dark"] else p["ramp"][1]}"/>')
        cv.text(px + pw / 2, 33, label, 10.5, p["dim"], 2, None, "middle")
        px -= 6
    lines = textwrap.wrap(desc, 58)
    if len(lines) > 2:
        lines = lines[:2]
        lines[1] = lines[1][:55].rstrip() + "..."
    for i, ln in enumerate(lines):
        cv.text(20, 66 + i * 18, ln, 11, p["text"], 4 + i)
    x = 20
    for i, chip in enumerate(chips):
        cw = len(chip) * 6.3 + 22
        cv.raw(f'<rect class="p d{8 + i * 2}" x="{f(x)}" y="112" width="{f(cw)}" height="22" rx="6" fill="{p["tile"]}"/>')
        cv.text(x + cw / 2, 127, chip, 10.5, p["tile_text"], 8 + i * 2, "bold", "middle")
        x += cw + 8
    return h


# ----------------------------------------------------------------------------- main
def main():
    data = fetch_data()  # exits non-zero on a failed authenticated fetch, before anything is written
    os.makedirs(OUT, exist_ok=True)
    data["avatar"] = fetch_avatar()
    builders = {"hero": sec_hero, "about": sec_about, "stack": sec_stack, "stats": sec_stats,
                "streak": sec_streak, "footer": sec_footer}
    jobs = [(n, 880, builders[n]) for n in SECTIONS]
    jobs += [(f"project-{s[0]}", 430, (lambda cv, d, s=s: sec_project(cv, s))) for s in PROJECTS]
    for mode, pal in PALETTE.items():
        for name, width, fn in jobs:
            cv = Canvas(pal, width)
            h = fn(cv, data)
            path = os.path.join(OUT, f"{name}-{mode}.svg")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(cv.render(h))
            print(f"wrote {path}")


if __name__ == "__main__":
    main()
