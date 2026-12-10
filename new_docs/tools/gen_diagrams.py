"""Generate data-driven SVG images for the tutorial book (no matplotlib)."""
import math
import os

OUT = os.path.join(os.path.dirname(__file__), "..", "images")

W, H = 720, 400


def svg(name, body, W=W, H=H):
    doc = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
        'viewBox="0 0 %d %d" font-family="Helvetica, Arial, sans-serif">'
        '<rect width="%d" height="%d" fill="#fffdf7"/>%s</svg>'
        % (W, H, W, H, W, H, body)
    )
    path = os.path.join(OUT, name)
    with open(path, "w") as fh:
        fh.write(doc)
    print("wrote", path)


AX = "#5a5a52"
INK = "#2b3a55"


def axes(x0, y0, x1, y1, xlab, ylab):
    t = ""
    t += f'<line x1="{x0}" y1="{y0}" x2="{x1}" y2="{y0}" stroke="{AX}" stroke-width="1.5"/>'
    t += f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y1}" stroke="{AX}" stroke-width="1.5"/>'
    t += (f'<text x="{(x0+x1)/2}" y="{y0+44}" text-anchor="middle" '
          f'font-size="15" fill="{INK}">{xlab}</text>')
    t += (f'<text x="{x0-44}" y="{(y0+y1)/2}" text-anchor="middle" '
          f'font-size="15" fill="{INK}" transform="rotate(-90 {x0-44} {(y0+y1)/2})">{ylab}</text>')
    return t


# ------------------------------------------------------ hazard-shapes.svg
# ch-distributions: three parts with the same mean life, 40,000 h. Left,
# the hazard (per million hours) against age; right, the share still
# working. Weibull shape 0.7 (scale 31,600 h), exponential (mean 40,000 h),
# Weibull shape 4 (scale 44,130 h): each scale gives the mean 40,000 h.
YR = 8760.0
LAWS = [  # (label, colour, dash, shape, scale)
    ("Falling: early failures (Weibull, shape 0.7)", "#f47230", "3 5",
     0.7, 40000.0 / math.gamma(1 + 1 / 0.7)),
    ("Flat: random failures (exponential)", "#257de0", None, 1.0, 40000.0),
    ("Rising: wear-out (Weibull, shape 4)", "#00b894", "10 5",
     4.0, 40000.0 / math.gamma(1.25)),
]


def _hazard(age, k, lam):
    return k / lam * (age / lam) ** (k - 1)


def _surv(age, k, lam):
    return math.exp(-((age / lam) ** k))


def _panel(px0, title, ylab, yticks, ymax, fn):
    """One panel: x is age 0-6 years, y from 0 to ymax."""
    pw, top, bot = 290, 92, 330
    out = (f'<text x="{px0 + pw / 2}" y="{top - 16}" text-anchor="middle" '
           f'font-size="15" font-weight="bold" fill="{INK}">{title}</text>')
    for v in yticks:                                   # recessive grid
        yy = bot - v / ymax * (bot - top)
        out += (f'<line x1="{px0}" y1="{yy:.1f}" x2="{px0 + pw}" y2="{yy:.1f}" '
                f'stroke="#e4e1d8" stroke-width="1"/>'
                f'<text x="{px0 - 8}" y="{yy + 4:.1f}" text-anchor="end" '
                f'font-size="12" fill="{AX}">{v:g}</text>')
    for yr in range(7):
        xx = px0 + yr / 6 * pw
        out += (f'<text x="{xx:.1f}" y="{bot + 18}" text-anchor="middle" '
                f'font-size="12" fill="{AX}">{yr}</text>')
    out += (f'<line x1="{px0}" y1="{bot}" x2="{px0 + pw}" y2="{bot}" stroke="{AX}" stroke-width="1.5"/>'
            f'<line x1="{px0}" y1="{bot}" x2="{px0}" y2="{top}" stroke="{AX}" stroke-width="1.5"/>'
            f'<text x="{px0 + pw / 2}" y="{bot + 38}" text-anchor="middle" font-size="13" '
            f'fill="{INK}">age (years)</text>'
            f'<text x="{px0 - 42}" y="{(top + bot) / 2}" text-anchor="middle" font-size="13" '
            f'fill="{INK}" transform="rotate(-90 {px0 - 42} {(top + bot) / 2})">{ylab}</text>')
    for _label, colour, dash, k, lam in LAWS:
        pts = []
        for i in range(1, 601):     # dense near 0, where the falling hazard is steep
            age = 6 * YR * (i / 600) ** 2
            v = min(fn(age, k, lam), ymax)
            pts.append(f"{px0 + age / (6 * YR) * pw:.1f},{bot - v / ymax * (bot - top):.1f}")
        d = f' stroke-dasharray="{dash}"' if dash else ""
        out += (f'<polyline points="{" ".join(pts)}" fill="none" stroke="{colour}" '
                f'stroke-width="2.5" stroke-linecap="round"{d}/>')
    return out


t = (f'<text x="380" y="34" text-anchor="middle" font-size="18" font-weight="bold" '
     f'fill="{INK}">Three parts, one mean life: 40,000 hours</text>')
t += _panel(80, "Hazard: failures per million hours", "per million working hours",
            (0, 25, 50, 75, 100, 125, 150), 150,
            lambda a, k, lam: _hazard(a, k, lam) * 1e6)
t += _panel(450, "Share still working", "share of parts", (0, 0.25, 0.5, 0.75, 1.0), 1.0,
            _surv)
for i, (label, colour, dash, _k, _lam) in enumerate(LAWS):   # legend, text in ink
    lx, ly = (40, 290, 520)[i], 396
    d = f' stroke-dasharray="{dash}"' if dash else ""
    t += (f'<line x1="{lx}" y1="{ly - 4}" x2="{lx + 30}" y2="{ly - 4}" stroke="{colour}" '
          f'stroke-width="3" stroke-linecap="round"{d}/>'
          f'<text x="{lx + 36}" y="{ly}" font-size="12" fill="{INK}">{label.split(" (")[0]}</text>'
          f'<text x="{lx + 36}" y="{ly + 15}" font-size="11" fill="{AX}">({label.split(" (")[1]}</text>')
svg("hazard-shapes.svg", t, W=760, H=430)

# Plot frame shared by the next figure.
x0, y0, x1, y1 = 70, 320, 660, 70
ymax_plot = 100  # pixel row of the top of the plot area (must be above y0)


# ---------------------------------------------------- gauge4-converge.svg
# ch-trials: the running reliability of Gauge4 (a new gauge, day 90) over
# 16,000 trials, from two real runs with the fixed seed: one core (the
# book's numbers; 0.849 at 1,000 trials) and several cores (the GUI's
# default; the same for any 2 or more). The band is the exact 0.856
# (`raptor analytic`) +/- 1.96 standard errors: where 95 % of running
# answers should be at each trial count.
import json  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402

G4_EXACT, G4_STANDARD, G4_N = 0.8564, 0.85, 16000
_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _per_run_reliability(jobs):
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "g4.json")
        subprocess.run([sys.executable, "-m", "raptor.cli", "run",
                        os.path.join(_ROOT, "new_docs", "models", "Gauge4.rbds"),
                        "-n", str(G4_N), "-j", str(jobs), "--json", out,
                        "-f", "none", "--progress", "none"],
                       check=True, cwd=_ROOT)
        with open(out, encoding="utf-8") as fh:
            return [r["reliability"] for r in json.load(fh)["runs"]]


def _running(values):
    pts, total = [], 0.0
    for n, v in enumerate(values, start=1):
        total += v
        if n >= 10:
            pts.append((n, total / n))
    return pts


N_LO, N_HI, V_LO, V_HI = 10.0, float(G4_N), 0.70, 1.00
cx0, cy0, cx1, cy1 = 80, 330, 660, 70


def px(n):
    return cx0 + (math.log10(n) - math.log10(N_LO)) / (math.log10(N_HI) - math.log10(N_LO)) * (cx1 - cx0)


def py(v):
    return cy0 - (v - V_LO) / (V_HI - V_LO) * (cy0 - cy1)


def _thin(pts):
    """One point per pixel column is plenty for the line."""
    out, last = [], None
    for n, v in pts:
        x = round(px(n), 1)
        if x != last or n == pts[-1][0]:
            out.append((n, v))
            last = x
    return out


one = _thin(_running(_per_run_reliability(1)))
many = _thin(_running(_per_run_reliability(2)))
ns = sorted({int(round(10 ** (1 + k * (math.log10(G4_N) - 1) / 120))) for k in range(121)})
se = lambda n: math.sqrt(G4_EXACT * (1 - G4_EXACT) / n)  # noqa: E731
band = " ".join(f"{px(n):.1f},{py(min(V_HI, G4_EXACT + 1.96 * se(n))):.1f}" for n in ns)
band += " " + " ".join(f"{px(n):.1f},{py(max(V_LO, G4_EXACT - 1.96 * se(n))):.1f}" for n in ns[::-1])
t2 = axes(cx0, cy0, cx1, cy1, "trials so far (log scale)", "reliability so far")
t2 += f'<polygon points="{band}" fill="#8e44ad" fill-opacity="0.12"/>'
for g in (0.70, 0.75, 0.80, 0.85, 0.90, 0.95, 1.00):
    t2 += (f'<line x1="{cx0-5}" y1="{py(g):.1f}" x2="{cx0}" y2="{py(g):.1f}" stroke="{AX}"/>'
           f'<text x="{cx0-9}" y="{py(g)+4:.1f}" text-anchor="end" font-size="12" fill="{AX}">{g:.2f}</text>')
t2 += (f'<line x1="{cx0}" y1="{py(G4_STANDARD):.1f}" x2="{cx1}" y2="{py(G4_STANDARD):.1f}" '
       f'stroke="{AX}" stroke-width="1.2" stroke-dasharray="2 4"/>')
t2 += (f'<line x1="{cx0}" y1="{py(G4_EXACT):.1f}" x2="{cx1}" y2="{py(G4_EXACT):.1f}" '
       f'stroke="#c0392b" stroke-width="1.5" stroke-dasharray="8 5"/>')
t2 += ('<polyline points="' + " ".join(f"{px(n):.1f},{py(min(V_HI, max(V_LO, v))):.1f}" for n, v in many)
       + '" fill="none" stroke="#f47230" stroke-width="2" stroke-dasharray="6 3"/>')
t2 += ('<polyline points="' + " ".join(f"{px(n):.1f},{py(min(V_HI, max(V_LO, v))):.1f}" for n, v in one)
       + '" fill="none" stroke="#257de0" stroke-width="2.2"/>')
for g in (10, 100, 1000, 4000, 16000):
    t2 += (f'<line x1="{px(g):.1f}" y1="{cy0}" x2="{px(g):.1f}" y2="{cy0+5}" stroke="{AX}"/>'
           f'<text x="{px(g):.1f}" y="{cy0+20}" text-anchor="middle" font-size="12" fill="{AX}">{g:,}</text>')
# legend, bottom right: the lines are above 0.84 there
lx, ly = cx0 + 250, cy0 - 100
t2 += (f'<rect x="{lx-10}" y="{ly-14}" width="330" height="110" fill="#fffdf7" stroke="{AX}" stroke-width="0.6"/>'
       f'<line x1="{lx}" y1="{ly}" x2="{lx+30}" y2="{ly}" stroke="#257de0" stroke-width="2.2"/>'
       f'<text x="{lx+38}" y="{ly+4}" font-size="12" fill="{INK}">one core (0.849 at 1,000; 0.860 at 16,000)</text>'
       f'<line x1="{lx}" y1="{ly+20}" x2="{lx+30}" y2="{ly+20}" stroke="#f47230" stroke-width="2" stroke-dasharray="6 3"/>'
       f'<text x="{lx+38}" y="{ly+24}" font-size="12" fill="{INK}">several cores, the same fixed seed</text>'
       f'<rect x="{lx}" y="{ly+34}" width="30" height="10" fill="#8e44ad" fill-opacity="0.12"/>'
       f'<text x="{lx+38}" y="{ly+44}" font-size="12" fill="{INK}">exact ± 1.96 standard errors (95 %)</text>'
       f'<line x1="{lx}" y1="{ly+60}" x2="{lx+30}" y2="{ly+60}" stroke="#c0392b" stroke-width="1.5" stroke-dasharray="8 5"/>'
       f'<text x="{lx+38}" y="{ly+64}" font-size="12" fill="{INK}">exact answer, 0.856</text>'
       f'<line x1="{lx}" y1="{ly+80}" x2="{lx+30}" y2="{ly+80}" stroke="{AX}" stroke-width="1.2" stroke-dasharray="2 4"/>'
       f'<text x="{lx+38}" y="{ly+84}" font-size="12" fill="{INK}">the standard, 0.85</text>')
t2 += (f'<text x="{W/2}" y="34" text-anchor="middle" font-size="18" font-weight="bold" '
       f'fill="{INK}">Gauge4: more trials, less wobble</text>')
svg("gauge4-converge.svg", t2)


# ------------------------------------------------ block-diagram helpers
BOX_FILL, BOX_EDGE = "#eaf2f8", INK
DEFS = ('<defs><marker id="head" viewBox="0 0 10 10" refX="10" refY="5" '
        'markerWidth="9" markerHeight="9" markerUnits="userSpaceOnUse" orient="auto">'
        f'<path d="M0,0 L10,5 L0,10 Z" fill="{INK}"/></marker></defs>')


def box(x, y, w, h, label, sub=None, fill=BOX_FILL, edge=BOX_EDGE, ink=INK, size=13):
    out = (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" '
           f'stroke="{edge}" stroke-width="2"/>')
    cy = y + h / 2
    if sub:
        out += (f'<text x="{x+w/2}" y="{cy-2}" text-anchor="middle" font-size="{size}" fill="{ink}">{label}</text>'
                f'<text x="{x+w/2}" y="{cy+13}" text-anchor="middle" font-size="11" fill="{ink}">{sub}</text>')
    else:
        out += (f'<text x="{x+w/2}" y="{cy+4.5}" text-anchor="middle" font-size="{size}" fill="{ink}">{label}</text>')
    return out


def node(cx, cy, label, fill):
    return (f'<circle cx="{cx}" cy="{cy}" r="16" fill="{fill}"/>'
            f'<text x="{cx}" y="{cy+4.5}" text-anchor="middle" font-size="13" fill="#fff">{label}</text>')


def arrow(x1, y1, x2, y2):
    """Line whose arrow tip lands exactly on (x2, y2), the box edge."""
    return (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{INK}" '
            f'stroke-width="1.8" marker-end="url(#head)"/>')


def plain(x1, y1, x2, y2):
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{INK}" stroke-width="1.8"/>'


# -------------------------------------------------------- series-gauge.svg
# ch-first-model: the river-gauge station, five parts in series, with each
# part's 90-day reliability under its box and the product at the bottom.
SW, SH = 900, 260
t = f'<text x="{SW/2}" y="36" text-anchor="middle" font-size="18" font-weight="bold" fill="{INK}">Series: every part must work for the gauge to report</text>'
cy = 118
parts = [(80, 120, "Solar_Panel", "0.989"), (235, 150, "Charge_Controller", "0.965"),
         (420, 100, "Battery", "0.947"), (555, 120, "Level_Logger", "0.958"),
         (710, 120, "Cell_Modem", "0.866")]
t += node(36, cy, "S", "#27ae60") + node(SW - 30, cy, "E", "#c0392b")
t += arrow(52, cy, parts[0][0], cy)
for (xa, wa, _, _), (xb, _, _, _) in zip(parts, parts[1:]):
    t += arrow(xa + wa, cy, xb, cy)
t += arrow(parts[-1][0] + parts[-1][1], cy, SW - 46, cy)
for x, w, name, r in parts:
    t += box(x, cy - 25, w, 50, name, size=13)
    t += (f'<text x="{x + w/2}" y="{cy + 46}" text-anchor="middle" font-size="13" '
          f'fill="{INK}">R = {r}</text>')
t += (f'<text x="{SW/2}" y="232" text-anchor="middle" font-size="14" fill="#7b241c">'
      'R(gauge) = 0.989 × 0.965 × 0.947 × 0.958 × 0.866 ≈ 0.750 at day 90</text>')
svg("series-gauge.svg", DEFS + t, SW, SH)


# ------------------------------------------------------- parallel-gauge.svg
# ch-redundancy: Gauge2. The four power and sensing parts stay in series;
# the cellular and satellite modems are in parallel between a split node
# and the 1-of-2 node Either_Radio. 90-day reliability under each name.
PW, PH = 1000, 340
t = (f'<text x="{PW/2}" y="34" text-anchor="middle" font-size="18" font-weight="bold" '
     f'fill="{INK}">Parallel: the gauge reports while either modem works</text>')
cy = 150
chain = [(70, 112, "Solar_Panel", "0.989"), (204, 146, "Charge_Controller", "0.965"),
         (372, 90, "Battery", "0.947"), (484, 114, "Level_Logger", "0.958")]
t += node(34, cy, "S", "#27ae60") + node(PW - 26, cy, "E", "#c0392b")
t += arrow(50, cy, chain[0][0], cy)
for (xa, wa, _, _), (xb, _, _, _) in zip(chain, chain[1:]):
    t += arrow(xa + wa, cy, xb, cy)
split_x = 622
t += arrow(chain[-1][0] + chain[-1][1], cy, split_x - 9, cy)
for x, w_, name, r in chain:
    t += box(x, cy - 25, w_, 50, name, f"R = {r}", size=13)
rad_x, rad_w, rad_dy = 660, 116, 50
trunk = 800
t += plain(split_x, cy - rad_dy, split_x, cy + rad_dy)
t += plain(trunk, cy - rad_dy, trunk, cy + rad_dy)
for dy, name, r in ((-rad_dy, "Cell_Modem", "0.866"), (rad_dy, "Sat_Modem", "0.917")):
    y = cy + dy
    t += arrow(split_x, y, rad_x, y) + plain(rad_x + rad_w, y, trunk, y)
    t += box(rad_x, y - 22, rad_w, 44, name, f"R = {r}", size=13)
t += f'<circle cx="{split_x}" cy="{cy}" r="9" fill="#fff" stroke="{INK}" stroke-width="2"/>'
t += (f'<text x="{split_x - 6}" y="{cy + 42}" text-anchor="end" font-size="11" '
      f'fill="{INK}">Radio_Split</text>')
# The join node as the canvas draws it: a circle showing its rule, 1/2.
join_x, join_r = 870, 18
t += arrow(trunk, cy, join_x - join_r, cy)
t += (f'<circle cx="{join_x}" cy="{cy}" r="{join_r}" fill="#d5f5e3" stroke="#1e8449" '
      f'stroke-width="2"/><text x="{join_x}" y="{cy + 4.5}" text-anchor="middle" '
      f'font-size="13" font-weight="bold" fill="#145a32">1/2</text>')
t += (f'<text x="{join_x}" y="{cy + 38}" text-anchor="middle" font-size="12" '
      f'fill="#145a32">Either_Radio</text>'
      f'<text x="{join_x}" y="{cy + 53}" text-anchor="middle" font-size="11" '
      f'fill="#145a32">need 1 of 2</text>')
t += arrow(join_x + join_r, cy, PW - 42, cy)
t += (f'<text x="{PW/2}" y="268" text-anchor="middle" font-size="14" fill="#145a32">'
      'R(radios) = 1 − (1 − 0.866) × (1 − 0.917) = 1 − 0.134 × 0.083 ≈ 0.989</text>')
t += (f'<text x="{PW/2}" y="298" text-anchor="middle" font-size="14" fill="#7b241c">'
      'R(gauge) = 0.989 × 0.965 × 0.947 × 0.958 × 0.989 ≈ 0.856 at day 90</text>')
svg("parallel-gauge.svg", DEFS + t, PW, PH)


# ---------------------------------------------------- shared-converter.svg
# ch-dependency: the same gauge drawn twice. The four series parts are one
# box (their product, 0.866). Top: the colleague's drawing, with the DC-DC
# converter inside the cellular branch only, so the satellite modem seems
# not to need it. Bottom: the honest drawing, the converter in series.
CW, CH = 900, 520
RED, GREEN = "#7b241c", "#145a32"


def join_node(x, y, r=17):
    return (f'<circle cx="{x}" cy="{y}" r="{r}" fill="#d5f5e3" stroke="#1e8449" '
            f'stroke-width="2"/><text x="{x}" y="{y + 4.5}" text-anchor="middle" '
            f'font-size="12" font-weight="bold" fill="{GREEN}">1/2</text>')


def split_node(x, y):
    return f'<circle cx="{x}" cy="{y}" r="8" fill="#fff" stroke="{INK}" stroke-width="2"/>'


def gauge_row(cy, converter_in_series):
    out = node(34, cy, "S", "#27ae60") + node(CW - 26, cy, "E", "#c0392b")
    four_x, four_w = 68, 150
    out += arrow(50, cy, four_x, cy)
    out += box(four_x, cy - 25, four_w, 50, "Other four parts", "R = 0.866", size=13)
    x = four_x + four_w
    conv_w = 140
    if converter_in_series:
        conv_x = x + 34
        out += arrow(x, cy, conv_x, cy)
        out += box(conv_x, cy - 25, conv_w, 50, "DC_DC_Converter", "R = 0.958",
                   fill="#fdebd0", edge="#b9770e", size=12)
        x = conv_x + conv_w
    split_x = x + 40
    out += arrow(x, cy, split_x - 8, cy) + split_node(split_x, cy)
    dy = 48
    out += plain(split_x, cy - dy, split_x, cy - 8) + plain(split_x, cy + 8, split_x, cy + dy)
    join_x = CW - 110
    trunk = join_x - 50
    out += plain(trunk, cy - dy, trunk, cy + dy)
    rad_w = 112
    rad_x = trunk - 30 - rad_w
    top = cy - dy
    if not converter_in_series:
        conv_x = split_x + 30
        out += arrow(split_x, top, conv_x, top)
        out += box(conv_x, top - 21, conv_w, 42, "DC_DC_Converter", "R = 0.958",
                   fill="#fdebd0", edge="#b9770e", size=12)
        out += arrow(conv_x + conv_w, top, rad_x, top)
    else:
        out += arrow(split_x, top, rad_x, top)
    out += box(rad_x, top - 21, rad_w, 42, "Cell_Modem", "R = 0.866", size=12)
    out += plain(rad_x + rad_w, top, trunk, top)
    bot = cy + dy
    out += arrow(split_x, bot, rad_x, bot)
    out += box(rad_x, bot - 21, rad_w, 42, "Sat_Modem", "R = 0.917", size=12)
    out += plain(rad_x + rad_w, bot, trunk, bot)
    out += arrow(trunk, cy, join_x - 17, cy) + join_node(join_x, cy)
    out += arrow(join_x + 17, cy, CW - 42, cy)
    return out


t = (f'<text x="{CW/2}" y="32" text-anchor="middle" font-size="18" font-weight="bold" '
     f'fill="{INK}">One converter feeds both modems: two drawings</text>')
t += (f'<text x="24" y="66" font-size="14" font-weight="bold" fill="{RED}">'
      'Wrong: the converter drawn in the cellular branch only</text>')
t += gauge_row(140, converter_in_series=False)
t += (f'<text x="{CW/2}" y="232" text-anchor="middle" font-size="14" fill="{RED}">'
      'R = 0.866 × (1 − (1 − 0.866 × 0.958) × (1 − 0.917)) ≈ 0.854: '
      'the satellite modem seems to cover a dead converter</text>')
t += f'<line x1="24" y1="262" x2="{CW - 24}" y2="262" stroke="#d5d8dc" stroke-width="1.5"/>'
t += (f'<text x="24" y="296" font-size="14" font-weight="bold" fill="{GREEN}">'
      'Honest: the converter in series, because both modems need it</text>')
t += gauge_row(370, converter_in_series=True)
t += (f'<text x="{CW/2}" y="462" text-anchor="middle" font-size="14" fill="{GREEN}">'
      'R = 0.866 × 0.958 × (1 − 0.134 × 0.083) ≈ 0.820</text>')
t += (f'<text x="{CW/2}" y="492" text-anchor="middle" font-size="13" fill="{INK}">'
      'A dead converter silences both modems. Only the bottom drawing says so.</text>')
svg("shared-converter.svg", DEFS + t, CW, CH)


# ---------------------------------------------------------- kofn-hexa.svg
# ch-voting: Hexa1. Power, Flight_Controller and Navigation in series (every
# arm needs them), then six arms (ESC, motor and propeller each) between
# Arm_Split and the 5-of-6 node Enough_Arms. Chance of failure in one
# 30-minute flight under each part.
KW, KH = 1000, 460
t = (f'<text x="{KW/2}" y="34" text-anchor="middle" font-size="18" font-weight="bold" '
     f'fill="{INK}">k-of-n: the hexacopter lands safely while 5 of its 6 arms work</text>')
ys = [92 + 44 * i for i in range(6)]
cy = (ys[0] + ys[-1]) / 2
t += node(30, cy, "S", "#27ae60") + node(KW - 26, cy, "E", "#c0392b")
chain = [(66, 96, "Power", "0.00005"), (190, 146, "Flight_Controller", "0.000025"),
         (364, 112, "Navigation", "0.00005")]
t += arrow(46, cy, chain[0][0], cy)
for (xa, wa, _, _), (xb, _, _, _) in zip(chain, chain[1:]):
    t += arrow(xa + wa, cy, xb, cy)
for x, w_, name, q in chain:
    t += box(x, cy - 25, w_, 50, name, f"q = {q}", size=13)
split_x = 528
t += arrow(chain[-1][0] + chain[-1][1], cy, split_x - 8, cy)
arm_x, arm_w, arm_h = 576, 112, 34
trunk = 740
t += plain(split_x, ys[0], split_x, cy - 8) + plain(split_x, cy + 8, split_x, ys[-1])
t += plain(trunk, ys[0], trunk, ys[-1])
for i, y in enumerate(ys):
    t += arrow(split_x, y, arm_x, y) + plain(arm_x + arm_w, y, trunk, y)
    t += box(arm_x, y - arm_h / 2, arm_w, arm_h, f"Arm_{i + 1}", size=13)
t += f'<circle cx="{split_x}" cy="{cy}" r="8" fill="#fff" stroke="{INK}" stroke-width="2"/>'
t += (f'<text x="{split_x}" y="{ys[-1] + 34}" text-anchor="middle" font-size="11" '
      f'fill="{INK}">Arm_Split</text>')
t += (f'<text x="{arm_x + arm_w / 2}" y="{ys[-1] + 34}" text-anchor="middle" font-size="12" '
      f'fill="{INK}">each arm: q = 0.00025</text>')
join_x, join_r = 830, 20
t += arrow(trunk, cy, join_x - join_r, cy)
t += (f'<circle cx="{join_x}" cy="{cy}" r="{join_r}" fill="#d5f5e3" stroke="#1e8449" '
      f'stroke-width="2"/><text x="{join_x}" y="{cy + 4.5}" text-anchor="middle" '
      f'font-size="13" font-weight="bold" fill="#145a32">5/6</text>')
t += (f'<text x="{join_x}" y="{cy + 40}" text-anchor="middle" font-size="12" '
      f'fill="#145a32">Enough_Arms</text>'
      f'<text x="{join_x}" y="{cy + 55}" text-anchor="middle" font-size="11" '
      f'fill="#145a32">need 5 of 6</text>')
t += arrow(join_x + join_r, cy, KW - 42, cy)
t += (f'<text x="{KW/2}" y="386" text-anchor="middle" font-size="14" fill="#145a32">'
      'Arms: lost only when 2 or more of the 6 fail, about 15 × 0.00025² ≈ 0.0000009 a flight</text>')
t += (f'<text x="{KW/2}" y="414" text-anchor="middle" font-size="14" fill="#7b241c">'
      'Series parts: 0.00005 + 0.000025 + 0.00005 ≈ 0.000125 a flight, over 100 times more</text>')
t += (f'<text x="{KW/2}" y="442" text-anchor="middle" font-size="12" fill="{INK}">'
      'q = chance of failure in one 30-minute flight</text>')
svg("kofn-hexa.svg", DEFS + t, KW, KH)


# -------------------------------------------------------- hexa-margin.svg
# ch-voting: the degraded state. Three views of the hexacopter from above:
# six arms working (margin 1), one arm failed (degraded, margin 0), two
# arms failed (down).
MW, MH = 900, 330


def rotor_ring(cx, cy, failed, colour):
    out = ""
    pts = [(cx + 62 * math.cos(math.radians(90 + 60 * i)),
            cy - 62 * math.sin(math.radians(90 + 60 * i))) for i in range(6)]
    for i, (x, y) in enumerate(pts):
        out += f'<line x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}" stroke="#7f8c8d" stroke-width="5"/>'
    out += f'<circle cx="{cx}" cy="{cy}" r="16" fill="{colour}" stroke="{INK}" stroke-width="2"/>'
    for i, (x, y) in enumerate(pts):
        if i in failed:
            out += (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="19" fill="#ecf0f1" stroke="#95a5a6" '
                    f'stroke-width="2" stroke-dasharray="4 3"/>'
                    f'<text x="{x:.1f}" y="{y + 6:.1f}" text-anchor="middle" font-size="18" '
                    f'font-weight="bold" fill="#c0392b">×</text>')
        else:
            out += (f'<circle cx="{x:.1f}" cy="{y:.1f}" r="19" fill="#eaf2f8" stroke="{INK}" '
                    f'stroke-width="2"/><text x="{x:.1f}" y="{y + 4.5:.1f}" text-anchor="middle" '
                    f'font-size="12" fill="{INK}">{i + 1}</text>')
    return out


t = (f'<text x="{MW/2}" y="32" text-anchor="middle" font-size="18" font-weight="bold" '
     f'fill="{INK}">Margin: how many more arms can fail (need 5 of 6)</text>')
panels = [(150, set(), "#27ae60", "6 of 6 work: Green", "margin 1: fly the survey"),
          (450, {2}, "#f1c40f", "5 of 6 work: Yellow, degraded", "margin 0: land now"),
          (750, {2, 4}, "#c0392b", "4 of 6 work: Red, down", "control is lost")]
for cx, failed, colour, line1, line2 in panels:
    t += rotor_ring(cx, 150, failed, colour)
    t += (f'<text x="{cx}" y="268" text-anchor="middle" font-size="14" font-weight="bold" '
          f'fill="{INK}">{line1}</text>'
          f'<text x="{cx}" y="292" text-anchor="middle" font-size="13" fill="{INK}">{line2}</text>')
svg("hexa-margin.svg", DEFS + t, MW, MH)


# ------------------------------------------------------- exact-gauge4.svg
# ch-exact: how the exact solver works out Gauge4 at day 90. It asks about
# one part at a time; every "no" on a series part ends in Silent, and the
# modems give two routes to Reports. Part reliabilities at 2,160 h from
# `raptor analytic models/Gauge4.rbds` (the Elements tab).
EW, EH = 1154, 450
SILENT_FILL, SILENT_EDGE = "#fadbd8", "#922b21"
OK_FILL, OK_EDGE = "#d5f5e3", "#1e8449"


def small(x, y, text, anchor="middle", fill=INK, size=11):
    return (f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
            f'fill="{fill}">{text}</text>')


t = (f'<text x="{EW/2}" y="34" text-anchor="middle" font-size="18" font-weight="bold" '
     f'fill="{INK}">The exact solver asks about one part at a time (Gauge4, day 90)</text>')
cy, bw, bh = 120, 132, 50
series = [("Solar_Panel", "0.9893"), ("Charge_Controller", "0.9646"), ("Battery", "0.99999"),
          ("Level_Logger", "0.9577"), ("DC_DC_Converter", "0.9577")]
xs = [24 + 156 * i for i in range(len(series))]
silent_y = 318
for i, (x, (name, r)) in enumerate(zip(xs, series)):
    t += box(x, cy - bh / 2, bw, bh, f"{name}?", f"works: {r}", size=12)
    if i + 1 < len(xs):
        t += arrow(x + bw, cy, xs[i + 1], cy) + small(x + bw + 12, cy - 8, "yes")
    t += arrow(x + bw / 2, cy + bh / 2, x + bw / 2, silent_y) + small(x + bw / 2 + 6, cy + 52, "no", "start")
cell_x = xs[-1] + 156
t += arrow(xs[-1] + bw, cy, cell_x, cy) + small(xs[-1] + bw + 12, cy - 8, "yes")
t += box(cell_x, cy - bh / 2, bw, bh, "Cell_Modem?", "works: 0.7400", size=12)
sat_cy = 222
t += box(cell_x, sat_cy - bh / 2, bw, bh, "Sat_Modem?", "works: 0.9172", size=12)
t += arrow(cell_x + bw / 2, cy + bh / 2, cell_x + bw / 2, sat_cy - bh / 2)
t += small(cell_x + bw / 2 + 6, cy + 50, "no: 0.2600", "start")
t += arrow(cell_x + bw / 2, sat_cy + bh / 2, cell_x + bw / 2, silent_y)
t += small(cell_x + bw / 2 + 6, sat_cy + 50, "no", "start")
rep_x, rep_w = cell_x + bw + 64, 130
for y, route in ((cy, "route A"), (sat_cy, "route B")):
    t += arrow(cell_x + bw, y, rep_x, y) + small(cell_x + bw + 30, y - 7, "yes")
    t += box(rep_x, y - bh / 2, rep_w, bh, "Reports", route, fill=OK_FILL, edge=OK_EDGE,
             ink="#145a32", size=14)
t += (f'<rect x="24" y="{silent_y}" width="{rep_x + rep_w - 24}" height="40" rx="6" '
      f'fill="{SILENT_FILL}" stroke="{SILENT_EDGE}" stroke-width="2"/>')
t += small((24 + rep_x + rep_w) / 2, silent_y + 25, "Silent at the visit", fill="#7b241c", size=14)
t += small(EW / 2, 392, "Five parts in series: 0.9893 × 0.9646 × 0.99999 × 0.9577 × 0.9577 = 0.875",
           size=14)
t += small(EW / 2, 420, "Reports = route A + route B = 0.875 × 0.7400 + 0.875 × 0.2600 × 0.9172 "
           "≈ 0.648 + 0.209 = 0.856", fill="#145a32", size=14)
svg("exact-gauge4.svg", DEFS + t, EW, EH)


# --------------------------------------------------- turbine-honeymoon.svg
# ch-transients: Turbine1 (hands-on repair only) over a 20-year life, from
# a real run: 1,000 trials on one core, the availability plot sampled
# every 8,760 h, so each sample is one year's availability. Dots: the mean
# of each year over the 1,000 turbines, with +/- 1.96 standard errors.
# Line: the average from year 1 to that year, which is what the
# Availability card shows for a run of that many years. Dashed: the exact
# long-run value 0.9893 (`raptor analytic --mode availability`). The run
# settings are written into a copy of the model (the CLI's -n and -t
# would put the sample interval back to 10 h).
TB_EXACT, TB_YEARS, TB_RUNS = 0.98930, 20, 1000


def _turbine_years():
    from raptor.api.series import parse_ao_file
    with tempfile.TemporaryDirectory() as tmp:
        with open(os.path.join(_ROOT, "new_docs", "models", "Turbine1.rbds"),
                  encoding="utf-8") as fh:
            model = json.load(fh)
        exp = model["experiment"]
        exp["term_condition"] = float(TB_YEARS * YR)
        exp["trials"] = TB_RUNS
        exp["recording"].update(event_log=False, ao_plot=True, ao_interval=YR)
        path = os.path.join(tmp, "Turbine1.rbds")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(model, fh)
        subprocess.run([sys.executable, "-m", "raptor.cli", "run", path, "-j", "1",
                        "-r", "ao-plot", "-o", tmp, "-f", "none", "--progress", "none"],
                       check=True, cwd=_ROOT)
        runs = parse_ao_file(os.path.join(tmp, "rpt_availability_plot_Turbine1.txt"))
    out = []
    for year in range(TB_YEARS):
        vals = [r["interval"][year] for r in runs]
        mean = sum(vals) / len(vals)
        sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (len(vals) - 1))
        out.append((year + 1, mean, sd / math.sqrt(len(vals))))
    return out


sys.path.insert(0, _ROOT)
TB = _turbine_years()
TV_LO, TV_HI = 0.986, 0.997
tx0, ty0, tx1, ty1 = 92, 330, 690, 70


def tpx(year):
    return tx0 + (year - 0.5) / TB_YEARS * (tx1 - tx0)


def tpy(v):
    return ty0 - (v - TV_LO) / (TV_HI - TV_LO) * (ty0 - ty1)


t3 = axes(tx0, ty0, tx1, ty1, "year of the turbine's life", "availability")
t3 = t3.replace(f'x="{tx0-44}"', f'x="{tx0-62}"').replace(f'rotate(-90 {tx0-44}', f'rotate(-90 {tx0-62}')
for g in (0.986, 0.988, 0.990, 0.992, 0.994, 0.996):
    t3 += (f'<line x1="{tx0}" y1="{tpy(g):.1f}" x2="{tx1}" y2="{tpy(g):.1f}" stroke="#e4e1d8"/>'
           f'<text x="{tx0-8}" y="{tpy(g)+4:.1f}" text-anchor="end" font-size="12" fill="{AX}">{g:.3f}</text>')
for yr in (1, 5, 10, 15, 20):
    t3 += (f'<line x1="{tpx(yr):.1f}" y1="{ty0}" x2="{tpx(yr):.1f}" y2="{ty0+5}" stroke="{AX}"/>'
           f'<text x="{tpx(yr):.1f}" y="{ty0+20}" text-anchor="middle" font-size="12" fill="{AX}">{yr}</text>')
t3 += (f'<line x1="{tx0}" y1="{tpy(TB_EXACT):.1f}" x2="{tx1}" y2="{tpy(TB_EXACT):.1f}" '
       f'stroke="#c0392b" stroke-width="1.5" stroke-dasharray="8 5"/>')
avg, total = [], 0.0
for year, mean, _se in TB:
    total += mean
    avg.append((year, total / year))
t3 += ('<polyline points="' + " ".join(f"{tpx(y):.1f},{tpy(v):.1f}" for y, v in avg)
       + '" fill="none" stroke="#f47230" stroke-width="2.2"/>')
for year, mean, se in TB:
    x = tpx(year)
    t3 += (f'<line x1="{x:.1f}" y1="{tpy(mean + 1.96 * se):.1f}" x2="{x:.1f}" '
           f'y2="{tpy(mean - 1.96 * se):.1f}" stroke="#257de0" stroke-width="1.4"/>'
           f'<circle cx="{x:.1f}" cy="{tpy(mean):.1f}" r="4" fill="#257de0"/>')
first = TB[0][1]
t3 += small(tpx(1) + 12, tpy(first) - 8, f"year 1: {first:.4f}", "start", size=12)
lx, ly = tx0 + 300, ty1 + 14
t3 += (f'<rect x="{lx-10}" y="{ly-14}" width="300" height="72" fill="#fffdf7" stroke="{AX}" stroke-width="0.6"/>'
       f'<circle cx="{lx+15}" cy="{ly}" r="4" fill="#257de0"/>'
       f'<line x1="{lx+15}" y1="{ly-7}" x2="{lx+15}" y2="{ly+7}" stroke="#257de0" stroke-width="1.4"/>'
       f'<text x="{lx+38}" y="{ly+4}" font-size="12" fill="{INK}">each year on its own (± 1.96 SE)</text>'
       f'<line x1="{lx}" y1="{ly+22}" x2="{lx+30}" y2="{ly+22}" stroke="#f47230" stroke-width="2.2"/>'
       f'<text x="{lx+38}" y="{ly+26}" font-size="12" fill="{INK}">average from year 1 (the card)</text>'
       f'<line x1="{lx}" y1="{ly+44}" x2="{lx+30}" y2="{ly+44}" stroke="#c0392b" stroke-width="1.5" stroke-dasharray="8 5"/>'
       f'<text x="{lx+38}" y="{ly+48}" font-size="12" fill="{INK}">exact long-run value, 0.9893</text>')
t3 += (f'<text x="{W/2}" y="34" text-anchor="middle" font-size="18" font-weight="bold" '
       f'fill="{INK}">Turbine1: the first year is the best year (1,000 turbines)</text>')
svg("turbine-honeymoon.svg", t3)


# ------------------------------------------------------- pool-timeline.svg
# ch-sparing: a shared pool of two spare gearboxes with one-for-one
# stock-level ordering (order level 1, quantity 1, 16 weeks), drawn as the
# engine plays it. An illustration, not a run: T05 takes a spare at week 4
# (order A), T11 at week 10 (order B, the shelf is now empty); T03 fails at
# week 15 and waits. Order A arrives at week 20 and goes to T03, and only
# then is order C placed (RAPTOR's stock-level order is placed when a
# spare leaves the shelf). B refills the shelf at week 26, C at week 36.
PW, PH = 900, 420
WK0, WK1 = 0, 44
px0, px1 = 90, 860


def wx(week):
    return px0 + (week - WK0) / (WK1 - WK0) * (px1 - px0)


ORDER_COLOUR, FAIL_COLOUR, WAIT_FILL = "#257de0", "#c0392b", "#fadbd8"
t4 = (f'<text x="{PW/2}" y="32" text-anchor="middle" font-size="18" font-weight="bold" '
      f'fill="{INK}">Two spare gearboxes, 16-week orders, as RAPTOR Studio places them</text>')
# order bars
for row, (label, start) in enumerate((("order A", 4), ("order B", 10), ("order C", 20))):
    y = 62 + row * 30
    t4 += (f'<rect x="{wx(start):.1f}" y="{y}" width="{wx(start + 16) - wx(start):.1f}" '
           f'height="18" rx="4" fill="{ORDER_COLOUR}" fill-opacity="0.18" stroke="{ORDER_COLOUR}"/>'
           + small(wx(start) + 8, y + 13, f"{label}: placed week {start}, arrives week {start + 16}",
                   "start", size=12))
# failures
fy = 185
t4 += small(px0 - 12, fy + 4, "failures", "end", size=12)
for week, name, note in ((4, "T05", "takes a spare"), (10, "T11", "takes the last"),
                         (15, "T03", "finds none")):
    x = wx(week)
    t4 += (f'<path d="M{x:.1f},{fy - 9} L{x + 9:.1f},{fy + 7} L{x - 9:.1f},{fy + 7} Z" '
           f'fill="{FAIL_COLOUR}"/>' + small(x, fy + 24, name, size=12)
           + small(x, fy + 38, note, fill=AX, size=11))
# stock step line
sy0, sy1 = 360, 250          # stock 0 and stock 2

def sy(stock):
    return sy0 - stock / 2 * (sy0 - sy1)


t4 += (f'<rect x="{wx(15):.1f}" y="{sy1 - 6}" width="{wx(20) - wx(15):.1f}" '
       f'height="{sy0 - sy1 + 6}" fill="{WAIT_FILL}"/>')
t4 += small((wx(15) + wx(20)) / 2, sy1 - 12, "T03 waits 5 weeks", fill="#7b241c", size=12)
for s in (0, 1, 2):
    t4 += (f'<line x1="{px0}" y1="{sy(s):.1f}" x2="{px1}" y2="{sy(s):.1f}" stroke="#e4e1d8"/>'
           + small(px0 - 8, sy(s) + 4, str(s), "end", fill=AX, size=12))
t4 += (f'<text x="{px0 - 48}" y="{(sy0 + sy1) / 2}" text-anchor="middle" font-size="13" '
       f'fill="{INK}" transform="rotate(-90 {px0 - 48} {(sy0 + sy1) / 2})">on the shelf</text>')
steps = [(0, 2), (4, 1), (10, 0), (26, 1), (36, 2), (WK1, 2)]
pts = []
for (w0, s0), (w1, _s1) in zip(steps, steps[1:]):
    pts += [f"{wx(w0):.1f},{sy(s0):.1f}", f"{wx(w1):.1f},{sy(s0):.1f}"]
t4 += ('<polyline points="' + " ".join(pts) + '" fill="none" stroke="#00b894" stroke-width="2.6"/>')
t4 += small(wx(20) - 4, sy(0) + 18, "A arrives: it goes to T03, and order C is placed",
            "end", size=11, fill=AX)
for week in (26, 36):
    t4 += small(wx(week) + 4, sy(0) + 18, "B arrives" if week == 26 else "C arrives",
                "start", size=11, fill=AX)
# week axis
t4 += f'<line x1="{px0}" y1="{sy0 + 26}" x2="{px1}" y2="{sy0 + 26}" stroke="{AX}" stroke-width="1.2"/>'
for week in range(0, WK1 + 1, 4):
    t4 += (f'<line x1="{wx(week):.1f}" y1="{sy0 + 26}" x2="{wx(week):.1f}" y2="{sy0 + 31}" stroke="{AX}"/>'
           + small(wx(week), sy0 + 44, str(week), fill=AX, size=11))
t4 += small((px0 + px1) / 2, sy0 + 58, "weeks", size=12)
svg("pool-timeline.svg", t4, PW, PH + 20)


# ------------------------------------------------------- crane-queue.svg
# ch-crews: two turbines need the one crane at the same time. From a real
# run: WindFarm3, run 1 on one core (`raptor run -n 1 -j 1 -r events`),
# hours 172,717.88 to 173,427.47 (year 20). Generator_05 fails; 2.5 days
# later Generator_08 fails. Each waits its pre-repair delay (mobilisation
# 336 h plus a lift window: 396.47 h and 354.73 h). T05's delay ends
# first and takes the crane (143.66 h); T08's ends 0.8 days later and
# queues for 124.79 h until the crane is free, then repairs (145.46 h).
# Each ends with the 24 h recommissioning, after the crane has gone.
QW, QH = 900, 330
Q0 = 172717.882413
Q_EVENTS = {
    "T05": (172717.882413, 173114.354889, 173114.354889, 173258.013362, 173282.013362),
    "T08": (172778.494157, 173133.222350, 173258.013362, 173403.473788, 173427.473788),
}
D0, D1 = 0, 32
qx0, qx1 = 150, 870


def qx(hour):
    day = (hour - Q0) / 24.0
    return qx0 + (day - D0) / (D1 - D0) * (qx1 - qx0)


DELAY_FILL, QUEUE_FILL, CRANE_FILL, POST_FILL = "#d6e4f5", "#fadbd8", "#f5b041", "#e8f6ef"
t5 = (f'<text x="{QW/2}" y="30" text-anchor="middle" font-size="18" font-weight="bold" '
      f'fill="{INK}">One crane, two generator changes (WindFarm3, one run, year 20)</text>')


def seg(x0, x1, y, fill, edge, label=None, ink=INK):
    s = (f'<rect x="{x0:.1f}" y="{y}" width="{max(x1 - x0, 1):.1f}" height="30" rx="3" '
         f'fill="{fill}" stroke="{edge}"/>')
    if label:
        s += small((x0 + x1) / 2, y + 20, label, fill=ink, size=11)
    return s


for row, (turbine, (fail, ready, start, done, back)) in enumerate(Q_EVENTS.items()):
    y = 62 + row * 62
    t5 += small(qx0 - 12, y + 14, f"{turbine}", "end", size=13)
    t5 += small(qx0 - 12, y + 28, "Generator", "end", fill=AX, size=11)
    t5 += (f'<path d="M{qx(fail):.1f},{y - 6} L{qx(fail) + 7:.1f},{y + 6} L{qx(fail) - 7:.1f},{y + 6} Z" '
           f'fill="#c0392b"/>')
    t5 += seg(qx(fail), qx(ready), y, DELAY_FILL, "#5d7fa3",
              f"pre-repair delay {(ready - fail) / 24:.1f} days")
    if start > ready:
        t5 += seg(qx(ready), qx(start), y, QUEUE_FILL, "#922b21",
                  f"queue {(start - ready) / 24:.1f} d", ink="#7b241c")
    t5 += seg(qx(start), qx(done), y, CRANE_FILL, "#9c640c", f"crane {(done - start) / 24:.1f} d")
    t5 += seg(qx(done), qx(back), y, POST_FILL, "#1e8449")
# the crane's own lane
cy = 62 + 2 * 62 + 6
t5 += small(qx0 - 12, cy + 20, "Crane", "end", size=13)
t5 += (f'<rect x="{qx0}" y="{cy}" width="{qx1 - qx0}" height="30" fill="#f4f2ec" stroke="#e4e1d8"/>')
t5 += seg(qx(Q_EVENTS["T05"][2]), qx(Q_EVENTS["T05"][3]), cy, CRANE_FILL, "#9c640c", "at T05")
t5 += seg(qx(Q_EVENTS["T08"][2]), qx(Q_EVENTS["T08"][3]), cy, CRANE_FILL, "#9c640c", "at T08")
t5 += small(qx(Q_EVENTS["T05"][1]) - 6, cy + 20, "free", "end", fill=AX, size=11)
# legend
ly = cy + 52
for i, (fill, edge, text) in enumerate((
        (DELAY_FILL, "#5d7fa3", "mobilisation and lift window"),
        (QUEUE_FILL, "#922b21", "waiting for the crane"),
        (CRANE_FILL, "#9c640c", "repair with the crane"),
        (POST_FILL, "#1e8449", "recommissioning, 1 day"))):
    lx = qx0 + i * 180
    t5 += (f'<rect x="{lx}" y="{ly}" width="16" height="12" fill="{fill}" stroke="{edge}"/>'
           + small(lx + 22, ly + 10, text, "start", size=11))
# day axis
ay = ly + 36
t5 += f'<line x1="{qx0}" y1="{ay}" x2="{qx1}" y2="{ay}" stroke="{AX}" stroke-width="1.2"/>'
for day in range(D0, D1 + 1, 4):
    xd = qx0 + (day - D0) / (D1 - D0) * (qx1 - qx0)
    t5 += (f'<line x1="{xd:.1f}" y1="{ay}" x2="{xd:.1f}" y2="{ay + 5}" stroke="{AX}"/>'
           + small(xd, ay + 18, str(day), fill=AX, size=11))
t5 += small((qx0 + qx1) / 2, ay + 34, "days after T05's generator fails", size=12)
svg("crane-queue.svg", t5, QW, QH + 20)


# ------------------------------------------------------ hidden-start.svg
# ch-standby: which generator carried each mains outage in one real run:
# Hospital1, trial 1 on one core (`raptor run -n 1 -j 1 -r events`), the
# hour of each "Prior=Standby" start. Gen_A's start was drawn as failing
# when it went back to standby after the outage at 37,839 h; the
# controller then started Gen_B at every outage until 75,095 h, when
# Gen_B's start failed too and the bus waited 1 h for a start by hand.
# Dark spells longer than the 10 s switch: 75,095.9 h (1 h),
# 123,316 h (1 h) and 155,985 h (0.15 h: the mains came back first).
HS_DEMANDS = (
    (1321.1, "A"), (2977.8, "A"), (9199.4, "A"), (12791.9, "A"), (13777.0, "A"),
    (15127.2, "A"), (18112.2, "A"), (24936.8, "A"), (27323.4, "A"), (30515.3, "A"),
    (36571.1, "A"), (37839.4, "A"), (40877.7, "B"), (42637.4, "B"), (43494.7, "B"),
    (44351.2, "B"), (44961.5, "B"), (49904.1, "B"), (49919.5, "B"), (50901.3, "B"),
    (52010.7, "B"), (52945.5, "B"), (55101.6, "B"), (58470.0, "B"), (60103.6, "B"),
    (64320.6, "B"), (64471.5, "B"), (64637.1, "B"), (66081.9, "B"), (70258.2, "B"),
    (71141.6, "B"), (73106.1, "B"), (73614.8, "B"), (75096.9, "A"), (77365.2, "A"),
    (77866.8, "A"), (81216.3, "A"), (82474.2, "A"), (87978.6, "A"), (89752.2, "A"),
    (92805.7, "A"), (94518.8, "A"), (99342.3, "A"), (100842.0, "A"), (104583.7, "A"),
    (111446.0, "A"), (111480.2, "A"), (112428.7, "A"), (117507.1, "A"), (121831.8, "A"),
    (123316.9, "A"), (125977.7, "A"), (128781.5, "A"), (128934.6, "A"), (131472.6, "A"),
    (133371.6, "A"), (135929.5, "A"), (136788.8, "A"), (138230.8, "A"), (141324.7, "A"),
    (144623.6, "A"), (145973.9, "A"), (148721.2, "A"), (150133.6, "A"), (153269.7, "A"),
    (156078.2, "A"), (156551.9, "A"), (161959.7, "A"), (165587.8, "A"), (167186.6, "A"),
    (170589.6, "A"), (170874.9, "A"), (171460.8, "A"), (171674.9, "A"), (174828.4, "A"),
)
HS_DARK = ((75095.9, "1 h"), (123316.0, "1 h"), (155985.0, "9 min"))
HW, HH = 900, 300
hx0, hx1 = 120, 870


def hx(hour):
    return hx0 + hour / 175200.0 * (hx1 - hx0)


t6 = (f'<text x="{HW/2}" y="30" text-anchor="middle" font-size="18" font-weight="bold" '
      f'fill="{INK}">Which generator carried each mains outage (Hospital1, one run, 20 years)</text>')
rows = {"A": 78, "B": 138}
for gen, y in rows.items():
    t6 += small(hx0 - 14, y + 5, f"Gen_{gen}", "end", size=13)
    t6 += f'<line x1="{hx0}" y1="{y}" x2="{hx1}" y2="{y}" stroke="#e4e1d8" stroke-width="1"/>'
# the stretch when Gen_A's next start was already decided to fail
sk0, sk1 = hx(37839.4), hx(75096.9)
t6 += (f'<rect x="{sk0:.1f}" y="{rows["A"] - 16}" width="{sk1 - sk0:.1f}" height="32" rx="4" '
       f'fill="#fadbd8" stroke="#922b21"/>')
t6 += small((sk0 + sk1) / 2, rows["A"] - 22, "Gen_A's next start will fail, and nobody knows (4.3 years)",
            fill="#7b241c", size=12)
for hour, gen in HS_DEMANDS:
    y = rows[gen]
    t6 += (f'<line x1="{hx(hour):.1f}" y1="{y - 10}" x2="{hx(hour):.1f}" y2="{y + 10}" '
           f'stroke="#1f618d" stroke-width="2"/>')
# dark spells longer than the switch
dy = 196
t6 += small(hx0 - 14, dy + 5, "Bus dark", "end", size=13)
t6 += small(hx0 - 14, dy + 19, "over 10 s", "end", fill=AX, size=11)
for hour, label in HS_DARK:
    t6 += (f'<path d="M{hx(hour):.1f},{dy - 9} L{hx(hour) + 8:.1f},{dy + 7} L{hx(hour) - 8:.1f},{dy + 7} Z" '
           f'fill="#c0392b"/>')
    t6 += small(hx(hour), dy + 24, label, fill="#7b241c", size=11)
# year axis
ay = 238
t6 += f'<line x1="{hx0}" y1="{ay}" x2="{hx1}" y2="{ay}" stroke="{AX}" stroke-width="1.2"/>'
for year in range(0, 21, 2):
    xd = hx(year * 8760)
    t6 += (f'<line x1="{xd:.1f}" y1="{ay}" x2="{xd:.1f}" y2="{ay + 5}" stroke="{AX}"/>'
           + small(xd, ay + 18, str(year), fill=AX, size=11))
t6 += small((hx0 + hx1) / 2, ay + 36, "years; each blue tick is one mains outage and the set that took the load",
            size=12)
svg("hidden-start.svg", t6, HW, HH)
