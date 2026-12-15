"""Shared style and isometric drawing helpers for the architecture diagrams.

Rendered as HTML/SVG at 1200x675 CSS px and captured at 2x (2400x1350), so every label
and number is exact text, not generated pixels.
"""
import pathlib as _pl
import re as _re

from math import cos, radians, sin

# Tier color code (outline, fill). Also the legend.
TIERS = {
    "platinum": ("#3F6FB0", "#EAF1FB"),   # steel blue
    "gold":     ("#B8860B", "#FBF4DF"),
    "silver":   ("#7B8494", "#F1F2F4"),
    "copper":   ("#B3592A", "#FBEDE4"),
    "app":      ("#2F3B52", "#FFFFFF"),   # Backup Appliance (open source)
    "other":    ("#9AA0AC", "#ECEEF1"),
}
ACCENT = "#2F6FA3"
INK, SUB = "#1A1D24", "#4A5160"

CSS = f"""
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ width: 1200px; height: 675px; font-family: Geist, Inter, system-ui, sans-serif; color: {INK};
       background: radial-gradient(1200px 500px at 100% 100%, #F3EEF6 0%, rgba(255,255,255,0) 60%),
                   radial-gradient(900px 400px at 0% 100%, #EEF3FA 0%, rgba(255,255,255,0) 60%), #FFFFFF;
       position: relative; overflow: hidden; }}
.abs {{ position: absolute; }}
h1 {{ position: absolute; left: 47px; top: 44px; font-size: 40px; font-weight: 700; letter-spacing: -0.5px; }}
.rule {{ position: absolute; left: 0; top: 104px; width: 110px; height: 3px;
         background: linear-gradient(90deg, rgba(47,111,163,0.15), {ACCENT}); }}
.subtitle {{ position: absolute; left: 44px; top: 114px; font-size: 18px; color: {ACCENT}; font-weight: 500; }}
.card {{ position: absolute; border: 1.6px solid; border-radius: 8px; padding: 7px 10px; line-height: 1.3; }}
.card h3 {{ font-size: 12.5px; font-weight: 700; margin-bottom: 2px; }}
.card .l {{ font-size: 10.5px; color: {SUB}; }}
.pill {{ position: absolute; border: 1.6px solid; border-radius: 20px; padding: 3px 12px; font-size: 11px;
         font-weight: 600; white-space: nowrap; background: #fff; }}
.lbl {{ position: absolute; font-size: 11px; color: {SUB}; white-space: nowrap; }}
.legend {{ position: absolute; left: 0; width: 1200px; display: flex; justify-content: center; gap: 34px; font-size: 11.5px; }}
.legend span {{ display: flex; align-items: center; gap: 6px; }}
.legend i {{ width: 13px; height: 13px; border-radius: 3px; border: 1.6px solid; display: inline-block; }}
.foot {{ position: absolute; left: 0; width: 1200px; text-align: center; font-size: 10.5px; color: #7A808C; }}
.metric {{ display: grid; grid-template-columns: auto 1fr; column-gap: 8px; font-size: 10.5px; color: {SUB}; margin-top: 4px; }}
.metric b {{ color: {INK}; font-weight: 700; text-align: right; }}
.tag {{ display: inline-block; font-size: 9.5px; font-weight: 700; letter-spacing: .4px; text-transform: uppercase;
        padding: 1px 6px; border-radius: 4px; margin-left: 6px; vertical-align: 1px; }}
"""


def legend(top):
    items = [("Platinum", "platinum"), ("Gold", "gold"), ("Silver", "silver"), ("Copper", "copper"),
             ("Backup Appliance (Open Source)", "app"), ("Other", "other")]
    spans = "".join(f'<span><i style="border-color:{TIERS[k][0]};background:{TIERS[k][1]}"></i>{n}</span>'
                    for n, k in items)
    return f'<div class="legend" style="top:{top}px">{spans}</div>'


def card(k, x, y, w, h, title, lines=(), metrics=None, extra="", tag=None, style=""):
    o, f = TIERS[k]
    t = f'<span class="tag" style="background:{o};color:#fff">{tag}</span>' if tag else ""
    body = "".join(f'<div class="l">{line}</div>' for line in lines)
    if metrics:
        body += '<div class="metric">' + "".join(f"<span>{a}</span><b>{b}</b>" for a, b in metrics) + "</div>"
    return (f'<div class="card" style="left:{x}px;top:{y}px;width:{w}px;height:{h}px;'
            f'border-color:{o};background:{f};{style}"><h3>{title}{t}</h3>{body}{extra}</div>')


# ---------- isometric drawing ----------
X = (cos(radians(30)), sin(radians(30)))
Y = (-cos(radians(30)), sin(radians(30)))


def _p(c, sx, sy):
    return (c[0] + sx * X[0] + sy * Y[0], c[1] + sx * X[1] + sy * Y[1])


def _poly(pts, fill, stroke="#5B5446", sw=1.2, extra=""):
    s = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    return f'<polygon points="{s}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round" {extra}/>'


def iso_box(cx, cy, a, b, h, top, left, right, stroke="#5B5446", mesh=None, uid="m"):
    """Top-face center (cx,cy), half-extents a (along X) and b (along Y), height h."""
    c = (cx, cy)
    t1, t2, t3, t4 = _p(c, -a, -b), _p(c, a, -b), _p(c, a, b), _p(c, -a, b)
    dn = lambda p: (p[0], p[1] + h)
    out = _poly([t1, t2, t3, t4], top, stroke)
    out += _poly([t4, t3, dn(t3), dn(t4)], left, stroke)
    out += _poly([t3, t2, dn(t2), dn(t3)], right, stroke)
    if mesh:  # crosshatch on the left face, clipped
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in [t4, t3, dn(t3), dn(t4)])
        out += (f'<clipPath id="{uid}"><polygon points="{pts}"/></clipPath>'
                f'<rect x="{min(t4[0], t3[0]) - 5}" y="{min(t4[1], t3[1]) - 5}" width="{abs(t3[0] - t4[0]) + 10}" '
                f'height="{h + abs(t3[1] - t4[1]) + 10}" fill="url(#{mesh})" clip-path="url(#{uid})" opacity=".55"/>')
    return out


DEFS = """<defs>
 <pattern id="mesh" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(30)">
   <path d="M0 0 L7 7 M7 0 L0 7" stroke="#7A6A50" stroke-width=".7"/></pattern>
 <filter id="glow" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="3.2" result="b"/>
   <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
 <filter id="shadow" x="-30%" y="-30%" width="160%" height="170%"><feDropShadow dx="0" dy="6" stdDeviation="6" flood-color="#2F3B52" flood-opacity=".18"/></filter>
</defs>"""


def spark(cx, cy, s=1.0, uid="sp"):
    return ('<g filter="url(#shadow)">' + iso_box(cx, cy, 58 * s, 58 * s, 52 * s, "#DCCDB2", "#B9A584", "#A48F6E",
                                                   mesh="mesh", uid=uid) + "</g>")


def ssd(cx, cy, s=1.0):  # slim external SSD (Gold)
    return ('<g filter="url(#shadow)">' + iso_box(cx, cy, 26 * s, 40 * s, 9 * s, "#3E434C", "#2A2E35", "#22262C", "#16181C")
            + f'<circle cx="{cx}" cy="{cy}" r="{3 * s}" fill="{TIERS["gold"][0]}"/></g>')


def hdd(cx, cy, s=1.0):  # desktop HDD hub (Silver)
    return ('<g filter="url(#shadow)">' + iso_box(cx, cy, 30 * s, 46 * s, 30 * s, "#5A606B", "#3B4048", "#30343B", "#1E2126")
            + "</g>")


def cloud(cx, cy, s=1.0, color="#B3592A", fill="#FBEDE4"):
    d = ("M -28 10 a 14 14 0 0 1 2 -27 a 18 18 0 0 1 33 -6 a 13 13 0 0 1 21 12 a 11 11 0 0 1 -2 21 z")
    return (f'<path d="{d}" transform="translate({cx} {cy}) scale({s})" fill="{fill}" stroke="{color}" '
            f'stroke-width="{2 / s:.2f}" stroke-linejoin="round"/>')


def laptop(cx, cy, s=1.0):
    base = iso_box(cx, cy + 22 * s, 40 * s, 28 * s, 3 * s, "#D5D9E0", "#B9BEC8", "#A9AEB8", "#5C6370")
    # screen: a parallelogram standing on the back edge
    b1 = _p((cx, cy + 22 * s), -40 * s, -28 * s)
    b2 = _p((cx, cy + 22 * s), 40 * s, -28 * s)
    up = lambda p: (p[0] - 6 * s, p[1] - 52 * s)
    screen = _poly([b1, b2, up(b2), up(b1)], "#E6E9EF", "#5C6370", 1.2)
    inner = [(b1[0] + 6 * s, b1[1] - 5 * s), (b2[0] - 4 * s, b2[1] - 5 * s), (up(b2)[0] - 3 * s, up(b2)[1] + 6 * s),
             (up(b1)[0] + 7 * s, up(b1)[1] + 6 * s)]
    return f'<g filter="url(#shadow)">{screen}{_poly(inner, "#6E7A93", "none")}{base}</g>'


def page(title, subtitle, body_html, svg_html):
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<h1>{title}</h1><div class="rule"></div><div class="subtitle">{subtitle}</div>
<svg class="abs" style="left:0;top:0" width="1200" height="675" viewBox="0 0 1200 675">{DEFS}{svg_html}</svg>
{body_html}</body></html>"""



_ICONS = _pl.Path(__file__).resolve().parent / "icons"


def icon(name, color, size=18):
    """Inline Lucide icon (ISC license, see icons/LICENSE)."""
    s = (_ICONS / f"{name}.svg").read_text()
    s = _re.sub(r"<!--.*?-->", "", s, flags=_re.S)
    s = s.replace('stroke="currentColor"', f'stroke="{color}"')
    s = _re.sub(r'width="24"\s+height="24"', f'width="{size}" height="{size}"', s, count=1)
    return s.replace("<svg", '<svg style="flex:none"', 1)


LAYER_CSS = """
.layer { position: absolute; left: 36px; width: 920px; display: flex; gap: 8px; }
.layer .name { flex: none; width: 112px; border-radius: 8px; background: #263043; color: #fff; font-weight: 700;
               font-size: 13px; display: flex; align-items: center; padding: 0 12px; line-height: 1.15; }
.layer .band { flex: 1; display: flex; gap: 7px; padding: 5px; border-radius: 9px; background: #F1F3F7; }
.icard { flex: 1; display: flex; align-items: center; gap: 8px; border: 1.5px solid; border-radius: 7px;
         padding: 4px 8px; background: #fff; min-width: 0; }
.icard b { display: block; font-size: 11.5px; line-height: 1.15; }
.icard span { display: block; font-size: 9.8px; color: #4A5160; line-height: 1.2; }
.side { position: absolute; left: 976px; width: 196px; border-radius: 10px; background: #F1F3F7; padding: 8px; }
.side h4 { text-align: center; font-size: 13.5px; margin: 2px 0 7px; }
.side .icard { margin-bottom: 6px; }
.up { position: absolute; left: 600px; width: 0; height: 0; border-left: 6px solid transparent;
      border-right: 6px solid transparent; border-bottom: 8px solid #2F6FA3; }
"""


def icard(k, ic, title, sub="", style=""):
    o, f = TIERS[k]
    col = o if k not in ("app", "other") else "#2F3B52"
    return (f'<div class="icard" style="border-color:{o};background:{f};{style}">{icon(ic, col)}'
            f'<div><b>{title}</b>{f"<span>{sub}</span>" if sub else ""}</div></div>')


def layer(top, height, name, cards, band_style=""):
    return (f'<div class="layer" style="top:{top}px;height:{height}px"><div class="name">{name}</div>'
            f'<div class="band" style="{band_style}">{"".join(cards)}</div></div>')
