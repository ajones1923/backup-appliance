#!/usr/bin/env python3
"""Build the storage tier performance report as .xlsx, .html and the inputs for the .docx.

Usage: build_report.py            (reads page/data/*.json, writes report/)
Then:  node build_report_docx.js  (reads report/docx_content.json + report/charts/*.png)

Throughput is decimal MB/s (10^6 bytes/s); latency in microseconds.
"""
import base64
import io
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter, LogLocator, NullLocator  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from openpyxl.drawing.image import Image as XLImage  # noqa: E402
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

HERE = Path(__file__).resolve().parent
DATA = HERE / "page" / "data"
OUT = HERE / "report"
CHARTS = OUT / "charts"
NAME = "Spark Storage Tier Performance"

READ, WRITE, MUTED = "#257de0", "#f47230", "#9c9c9c"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"

summary = json.load(open(DATA / "tier_summary.json"))["rows"]
rounds = json.load(open(DATA / "tier_rounds.json"))["rows"]
hardware = json.load(open(DATA / "tier_hardware.json"))["rows"]
S = {r["key"]: r for r in summary}
TIERS = [("platinum", "Platinum"), ("gold", "Gold"), ("silver", "Silver")]
ROLE = {
    "platinum": "Primary working storage inside the DGX Spark",
    "gold": "External fast storage for data sets and overflow",
    "silver": "Backup of Platinum and Gold (nightly snapshots)",
}
LINK_SHORT = {"platinum": "PCIe Gen5 x4", "gold": "USB 20 Gbps", "silver": "USB 5 Gbps"}
TEST_ORDER = ["seq_read_1m", "seq_read_1m_after_rand", "seq_write_1m", "rand_read_4k_q32t4",
              "rand_write_4k_q32t4", "rand_read_4k_q1t1", "rand_write_4k_q1t1"]
TEST_LABEL = {r["test"]: r["test_label"] for r in summary}
TEST_LABEL["seq_read_1m_round1"] = "Sequential read, 1 MiB, QD16 (round 1 of main run, not averaged)"


def v(tier, test, field):
    return S[f"{tier}:{test}"][field]


def fmt_int(x):
    return f"{x:,.0f}"


def fmt_iops(x):
    if x >= 1e6:
        return f"{x / 1e6:.2f}M"
    if x >= 1e4:
        return f"{x / 1e3:.1f}K"
    return f"{x:,.0f}"


def fmt_us(x):
    if x >= 1000:
        return f"{x / 1000:,.1f} ms"
    return f"{x:,.0f} µs"


def fmt_mbps(x):
    return f"{x / 1000:.2f} GB/s" if x >= 1000 else f"{x:,.0f} MB/s"


# ---------------------------------------------------------------- key metrics table
KEY_METRICS = [
    ("Sequential read, fresh data (MB/s)", "seq_read_1m", "mbps", fmt_int, "higher"),
    ("Sequential read, after random writes (MB/s)", "seq_read_1m_after_rand", "mbps", fmt_int, "higher"),
    ("Sequential write (MB/s)", "seq_write_1m", "mbps", fmt_int, "higher"),
    ("Random read 4K, QD32 × 4 (IOPS)", "rand_read_4k_q32t4", "iops", fmt_int, "higher"),
    ("Random write 4K, QD32 × 4 (IOPS)", "rand_write_4k_q32t4", "iops", fmt_int, "higher"),
    ("Random read 4K, QD1 (IOPS)", "rand_read_4k_q1t1", "iops", fmt_int, "higher"),
    ("Random write 4K, QD1 (IOPS)", "rand_write_4k_q1t1", "iops", fmt_int, "higher"),
    ("Random read 4K, QD1, mean latency (µs)", "rand_read_4k_q1t1", "lat_mean_us", fmt_int, "lower"),
    ("Random read 4K, QD1, p99 latency (µs)", "rand_read_4k_q1t1", "lat_p99_us", fmt_int, "lower"),
    ("Random write 4K, QD1, mean latency (µs)", "rand_write_4k_q1t1", "lat_mean_us", fmt_int, "lower"),
    ("Random write 4K, QD1, p99 latency (µs)", "rand_write_4k_q1t1", "lat_p99_us", fmt_int, "lower"),
]

TAKEAWAY = (
    f"On large sequential reads, Platinum delivers {v('platinum','seq_read_1m','gbps'):.2f} GB/s, "
    f"Gold {v('gold','seq_read_1m','gbps'):.2f} GB/s and Silver {v('silver','seq_read_1m','gbps'):.2f} GB/s. "
    f"On small random reads under load the gap widens to {fmt_iops(v('platinum','rand_read_4k_q32t4','iops'))}, "
    f"{fmt_iops(v('gold','rand_read_4k_q32t4','iops'))} and {fmt_iops(v('silver','rand_read_4k_q32t4','iops'))} IOPS, "
    "which is the difference between a working tier and a backup tier."
)

FINDINGS = [
    f"Platinum is the working tier. Its PCIe Gen5 link reads at {v('platinum','seq_read_1m','gbps'):.1f} GB/s, "
    f"about 9 times Gold and 67 times Silver, and serves {fmt_iops(v('platinum','rand_read_4k_q32t4','iops'))} "
    "random 4K reads per second under load.",
    f"Gold runs near the practical limit of its 20 Gbps USB link: {v('gold','seq_read_1m','gbps'):.2f} GB/s read and "
    f"{v('gold','seq_write_1m','gbps'):.2f} GB/s write. "
    f"Under load it does {fmt_iops(v('gold','rand_read_4k_q32t4','iops'))} random reads per second, "
    "about 28 times fewer than Platinum, because USB adds a protocol hop.",
    f"At one request at a time, Gold answers faster than Platinum: {v('gold','rand_read_4k_q1t1','lat_mean_us'):.0f} µs "
    f"against {v('platinum','rand_read_4k_q1t1','lat_mean_us'):.0f} µs for reads, and "
    f"{v('gold','rand_write_4k_q1t1','lat_mean_us'):.0f} µs against {v('platinum','rand_write_4k_q1t1','lat_mean_us'):.0f} µs "
    "for writes, which land in its cache. The internal drive's power saving adds time to each isolated request.",
    f"Silver streams at about {v('silver','seq_read_1m','mbps'):.0f} MB/s read and {v('silver','seq_write_1m','mbps'):.0f} MB/s "
    f"write, which suits nightly backups, but it manages only {fmt_int(v('silver','rand_read_4k_q32t4','iops'))} random reads "
    f"per second, with {v('silver','rand_read_4k_q1t1','lat_mean_us')/1000:.1f} ms per isolated read.",
    f"Both SSD tiers read sequentially much slower after random writes have scattered a file: Platinum drops from "
    f"{fmt_int(v('platinum','seq_read_1m','mbps'))} to {fmt_int(v('platinum','seq_read_1m_after_rand','mbps'))} MB/s "
    f"and Gold from {fmt_int(v('gold','seq_read_1m','mbps'))} to {fmt_int(v('gold','seq_read_1m_after_rand','mbps'))} MB/s. "
    "The hard drive does not change.",
    f"Platinum's sequential write varied most from round to round ({v('platinum','seq_write_1m','mbps_cv_pct'):.0f}% "
    "coefficient of variation) as the drive's write cache filled and flushed. Every other result varied by under 15%.",
]

METHOD = [
    "Tool: fio 3.36 on the DGX Spark (Ubuntu, kernel 6.14, aarch64), libaio engine, direct I/O, so the 128 GB of "
    "unified memory never served a read from cache.",
    "Each tier got a 16 GiB test file on its own ext4 filesystem: Platinum in the home directory on the internal drive, "
    "Gold on the Micron X10 and Silver on the Seagate. The files were deleted afterwards.",
    "Every test ran 3 s of warm-up then 20 s measured. Five rounds, rotating through the tiers inside each round, so a "
    "burst of background activity could not land on one tier only. Figures are the mean of the five rounds.",
    "Sequential reads on fresh data come from a second five-round run on newly written files. The main run's sequential "
    "reads in rounds 2–5 followed the previous round's 4K random writes, and are reported separately as "
    "\"after random writes\".",
    "Before starting, the run waited until the internal drive moved under 20 MB/s and the external drives under 1 MB/s "
    "for 30 s. The two Marketing AI Factory backup containers were paused, and ext4's one-time background setup on the "
    "new drives was suspended, for the duration.",
    "Sequential tests use 1 MiB blocks with 16 requests in flight. \"QD32 × 4\" means 4 jobs each with 32 requests in "
    "flight; \"QD1\" means one job with one request at a time, which shows latency.",
    "Throughput is decimal: 1 MB/s = 1,000,000 bytes per second and 1 GB/s = 1,000 MB/s, as drive makers quote it.",
]

CAVEATS = [
    "Short tests flatter the external SSD's writes: 20 s fits inside its fast write cache, so very long copies may "
    "write slower.",
    "Silver's random tests touch only a 16 GiB band of the disk, so its seek times are shorter than across the full 8 TB.",
    "Latency at one request at a time is end to end: it includes the host's interrupt and power-state handling as well "
    "as the drive.",
    "One run on one machine on one day. Results will move with drive temperature, fill level and firmware.",
]


# ---------------------------------------------------------------- charts
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
    "xtick.color": INK2, "ytick.color": INK, "text.color": INK, "svg.fonttype": "none",
})


def base_ax(fig_h):
    fig, ax = plt.subplots(figsize=(7.0, fig_h))
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(axis="y", length=0, labelsize=10)
    ax.tick_params(axis="x", length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    return fig, ax


def legend(ax, items):
    from matplotlib.patches import Patch
    ax.legend(handles=[Patch(color=c, label=l) for l, c in items], loc="lower center", ncol=len(items),
              bbox_to_anchor=(0.5, 1.0), frameon=False, fontsize=9, handlelength=1.0)


def log_axis(ax, fmt):
    ax.set_xscale("log")
    ax.xaxis.set_major_locator(LogLocator(base=10))
    ax.xaxis.set_minor_locator(NullLocator())
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: fmt(x)))


def chart_bars(name, pairs, colors, labels, xlabel, valfmt, xmax_pad=1.22):
    """Grouped horizontal bars: pairs = [(tier_label, [values...]), ...]."""
    fig, ax = base_ax(2.6)
    n = len(colors)
    h = 0.32
    ymax = len(pairs)
    for i, (tl, vals) in enumerate(pairs):
        y0 = ymax - 1 - i
        for j, val in enumerate(vals):
            y = y0 + (n - 1) / 2 * h - j * h
            ax.barh(y, val, height=h - 0.04, color=colors[j], linewidth=0)
            ax.annotate(valfmt(val), (val, y), xytext=(5, 0), textcoords="offset points", va="center", ha="left", fontsize=8.5, color=INK)
    ax.set_yticks([ymax - 1 - i for i in range(ymax)], [p[0] for p in pairs])
    ax.set_xlim(0, max(max(p[1]) for p in pairs) * xmax_pad)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"{x:,.0f}"))
    ax.set_xlabel(xlabel)
    legend(ax, list(zip(labels, colors)))
    fig.tight_layout()
    return save(fig, name)


def chart_dots(name, pairs, colors, labels, xlabel, valfmt, axfmt, whiskers=None):
    fig, ax = base_ax(2.6)
    ymax = len(pairs)
    off = 0.16
    for i, (tl, vals) in enumerate(pairs):
        y0 = ymax - 1 - i
        for j, val in enumerate(vals):
            y = y0 + off - j * 2 * off
            if whiskers:
                hi = whiskers[i][j]
                ax.plot([val, hi], [y, y], color=colors[j], linewidth=2, solid_capstyle="round")
                ax.plot([hi], [y], marker="|", color=colors[j], markersize=8, markeredgewidth=2)
                txt = f"{valfmt(val)} mean, {valfmt(hi)} p99"
                ax.text(hi * 1.25, y, txt, va="center", ha="left", fontsize=8.5)
            else:
                ax.text(val * 1.35, y, valfmt(val), va="center", ha="left", fontsize=8.5)
            ax.plot([val], [y], marker="o", markersize=8, color=colors[j], markeredgecolor="white",
                    markeredgewidth=1.5, zorder=3)
    ax.set_yticks([ymax - 1 - i for i in range(ymax)], [p[0] for p in pairs])
    ax.set_ylim(-0.6, ymax - 0.4)
    allv = [x for p in pairs for x in p[1]] + ([x for w in whiskers for x in w] if whiskers else [])
    lo, hi = min(allv), max(allv)
    import math
    ax.set_xlim(10 ** math.floor(math.log10(lo)), 10 ** (math.ceil(math.log10(hi)) + (1 if whiskers else 0.5)))
    log_axis(ax, axfmt)
    ax.set_xlabel(xlabel)
    legend(ax, list(zip(labels, colors)))
    fig.tight_layout()
    return save(fig, name)


def save(fig, name):
    CHARTS.mkdir(parents=True, exist_ok=True)
    fig.savefig(CHARTS / f"{name}.png", dpi=200, facecolor="white")
    buf = io.StringIO()
    fig.savefig(buf, format="svg", facecolor="white")
    plt.close(fig)
    svg = buf.getvalue()
    return svg[svg.index("<svg"):]


def axis_count(x):
    if x >= 1e6:
        return f"{x / 1e6:g}M"
    if x >= 1e3:
        return f"{x / 1e3:g}K"
    return f"{x:g}"


def axis_us(x):
    if x >= 1e6:
        return f"{x / 1e6:g} s"
    if x >= 1000:
        return f"{x / 1000:g} ms"
    return f"{x:g} µs"


TL = [t[1] for t in TIERS]
CH = {}
CH["seq"] = dict(
    title="Sequential throughput",
    sub="MB/s, mean of 5 rounds. 1 MiB blocks, 16 requests in flight. Read is on freshly written data.",
    svg=chart_bars("seq", [(l, [v(t, "seq_read_1m", "mbps"), v(t, "seq_write_1m", "mbps")]) for t, l in TIERS],
                   [READ, WRITE], ["Read", "Write"], "MB/s", lambda x: f"{x:,.0f}"))
CH["iops_load"] = dict(
    title="Random 4K IOPS under load",
    sub="Operations per second, log scale. 4 jobs × 32 requests in flight.",
    svg=chart_dots("iops_load", [(l, [v(t, "rand_read_4k_q32t4", "iops"), v(t, "rand_write_4k_q32t4", "iops")])
                                 for t, l in TIERS], [READ, WRITE], ["Read", "Write"], "IOPS (log scale)",
                   fmt_iops, axis_count))
CH["iops_qd1"] = dict(
    title="Random 4K IOPS at queue depth 1",
    sub="Operations per second, log scale. One job, one request at a time.",
    svg=chart_dots("iops_qd1", [(l, [v(t, "rand_read_4k_q1t1", "iops"), v(t, "rand_write_4k_q1t1", "iops")])
                                for t, l in TIERS], [READ, WRITE], ["Read", "Write"], "IOPS (log scale)",
                   fmt_iops, axis_count))
CH["lat_qd1"] = dict(
    title="Random 4K latency at queue depth 1",
    sub="Microseconds, log scale. The dot is the mean; the line runs to the 99th percentile.",
    svg=chart_dots("lat_qd1", [(l, [v(t, "rand_read_4k_q1t1", "lat_mean_us"), v(t, "rand_write_4k_q1t1", "lat_mean_us")])
                               for t, l in TIERS], [READ, WRITE], ["Read", "Write"], "Latency (log scale)",
                   fmt_us, axis_us,
                   whiskers=[[v(t, "rand_read_4k_q1t1", "lat_p99_us"), v(t, "rand_write_4k_q1t1", "lat_p99_us")]
                             for t, _ in TIERS]))
CH["fresh_vs_rand"] = dict(
    title="Sequential read: fresh data vs after random writes",
    sub="MB/s, mean of 5 rounds (4 for after random writes). Same 16 GiB file, read after 4K random writes over it.",
    svg=chart_bars("fresh_vs_rand", [(l, [v(t, "seq_read_1m", "mbps"), v(t, "seq_read_1m_after_rand", "mbps")])
                                     for t, l in TIERS], [READ, MUTED], ["Fresh data", "After random writes"],
                   "MB/s", lambda x: f"{x:,.0f}"))
CH["fresh_vs_rand"]["note"] = (
    "Both SSD tiers read far slower once random writes have scattered the file across the flash; the hard drive, which "
    "overwrites in place, does not change. Real workloads mix both, so sequential reads on a busy SSD tier fall between "
    "the two bars.")
CHART_ORDER = ["seq", "iops_load", "iops_qd1", "lat_qd1", "fresh_vs_rand"]


# ---------------------------------------------------------------- xlsx
def build_xlsx(path):
    wb = Workbook()
    F = "Arial"
    hdr_fill = PatternFill("solid", start_color="1F2A44")
    hdr_font = Font(name=F, bold=True, color="FFFFFF")
    body = Font(name=F)
    bold = Font(name=F, bold=True)
    thin = Border(bottom=Side(style="thin", color="DDDDDD"))
    title_font = Font(name=F, bold=True, size=14)
    note_font = Font(name=F, italic=True, color="666666", size=9)

    def header(ws, row, cols, widths=None):
        for i, c in enumerate(cols, 1):
            cell = ws.cell(row=row, column=i, value=c)
            cell.font, cell.fill = hdr_font, hdr_fill
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        if widths:
            for i, w in enumerate(widths, 1):
                ws.column_dimensions[get_column_letter(i)].width = w
        ws.row_dimensions[row].height = 32

    # --- Per Round (raw data, the source for every formula)
    pr = wb.active
    pr.title = "Per Round"
    cols = ["Run", "Round", "Tier", "Test", "Test description", "MB/s", "IOPS", "Mean latency (µs)",
            "p50 latency (µs)", "p99 latency (µs)", "p99.9 latency (µs)"]
    header(pr, 1, cols, [8, 7, 10, 24, 52, 11, 12, 13, 13, 13, 13])
    order = {t: i for i, t in enumerate(TEST_ORDER + ["seq_read_1m_round1"])}
    tier_i = {t: i for i, (t, _) in enumerate(TIERS)}
    rr = sorted(rounds, key=lambda r: (tier_i[r["tier"]], order[r["test"]], r["run"], r["round"]))
    for i, r in enumerate(rr, 2):
        vals = [r["run"], r["round"], r["tier_label"], r["test"], TEST_LABEL[r["test"]], r["mbps"], r["iops"],
                r["lat_mean_us"], r["lat_p50_us"], r["lat_p99_us"], r["lat_p999_us"]]
        for j, x in enumerate(vals, 1):
            c = pr.cell(row=i, column=j, value=x)
            c.font = body
            if j >= 6:
                c.number_format = "#,##0.0"
    last = len(rr) + 1
    pr.freeze_panes = "A2"
    pr.auto_filter.ref = f"A1:K{last}"
    n = last + 2
    pr.cell(row=n, column=1, value="Source: fio 3.36 JSON output, bench/results/2026-12-13_19-09 (run \"main\") and "
            "bench/results/2026-12-13_seq-read-fresh (run \"fresh\"). seq_read_1m_round1 is the main run's first "
            "sequential read, on fresh data; it is kept here but not averaged.").font = note_font

    rng = lambda col: f"'Per Round'!${col}$2:${col}${last}"  # noqa: E731

    # --- All Results (formulas over Per Round)
    ar = wb.create_sheet("All Results", 0)
    ar["A1"] = "All results: mean of the rounds, computed from the Per Round sheet"
    ar["A1"].font = title_font
    cols = ["Tier", "Device", "Test", "Test description", "Rounds", "MB/s (mean)", "MB/s (min)", "MB/s (max)",
            "IOPS (mean)", "IOPS variation (CV %)", "Mean latency (µs)", "p50 latency (µs)", "p99 latency (µs)",
            "p99.9 latency (µs)"]
    header(ar, 3, cols, [10, 26, 24, 46, 8, 12, 12, 12, 13, 12, 12, 12, 12, 12])
    row = 4
    ar_rows = {}
    for t, tl in TIERS:
        for test in TEST_ORDER:
            s = S[f"{t}:{test}"]
            crit = f'{rng("C")},$A{row},{rng("D")},$C{row}'
            ar.cell(row=row, column=1, value=tl)
            ar.cell(row=row, column=2, value=s["device"])
            ar.cell(row=row, column=3, value=test)
            ar.cell(row=row, column=4, value=s["test_label"])
            ar.cell(row=row, column=5, value=f"=COUNTIFS({crit})")
            ar.cell(row=row, column=6, value=f"=AVERAGEIFS({rng('F')},{crit})")
            ar.cell(row=row, column=7, value=f"=_xlfn.MINIFS({rng('F')},{crit})")
            ar.cell(row=row, column=8, value=f"=_xlfn.MAXIFS({rng('F')},{crit})")
            ar.cell(row=row, column=9, value=f"=AVERAGEIFS({rng('G')},{crit})")
            mask = f'({rng("C")}=$A{row})*({rng("D")}=$C{row})'
            ar.cell(row=row, column=10,
                    value=f"=SQRT(SUMPRODUCT({mask}*({rng('G')}-I{row})^2)/(E{row}-1))/I{row}")
            for col, src in zip((11, 12, 13, 14), "HIJK"):
                ar.cell(row=row, column=col, value=f"=AVERAGEIFS({rng(src)},{crit})")
            for col in range(1, 15):
                c = ar.cell(row=row, column=col)
                c.font, c.border = body, thin
                if col in (6, 7, 8, 9, 11, 12, 13, 14):
                    c.number_format = "#,##0"
                elif col == 10:
                    c.number_format = "0.0%"
            ar_rows[(t, test)] = row
            row += 1
    ar.freeze_panes = "A4"
    ar.cell(row=row + 1, column=1, value="Each value is the mean over the rounds on the Per Round sheet "
            "(5 rounds; 4 for sequential read after random writes). CV = standard deviation ÷ mean of IOPS "
            "across rounds.").font = note_font

    # --- Key Results (look-ups into All Results, plus ratios)
    kr = wb.create_sheet("Key Results", 0)
    kr["A1"] = "DGX Spark storage tier performance"
    kr["A1"].font = title_font
    kr["A2"] = "Measured December 13, 2026 with fio 3.36. Mean of 5 rounds per test."
    kr["A2"].font = note_font
    header(kr, 4, ["Metric", "Platinum", "Gold", "Silver", "Platinum ÷ Gold", "Platinum ÷ Silver", "Gold ÷ Silver",
                   "Better is"], [44, 14, 14, 14, 15, 16, 14, 10])
    colmap = {"mbps": "F", "iops": "I", "lat_mean_us": "K", "lat_p99_us": "M"}
    r0 = 5
    for i, (label, test, field, _, better) in enumerate(KEY_METRICS):
        r = r0 + i
        kr.cell(row=r, column=1, value=label).font = body
        for j, (t, _) in enumerate(TIERS):
            c = kr.cell(row=r, column=2 + j, value=f"='All Results'!{colmap[field]}{ar_rows[(t, test)]}")
            c.number_format, c.font = "#,##0", body
        for j, (a, b) in enumerate((("B", "C"), ("B", "D"), ("C", "D"))):
            c = kr.cell(row=r, column=5 + j, value=f"=IFERROR({a}{r}/{b}{r},\"\")")
            c.number_format, c.font = '0.00"x"', body
        kr.cell(row=r, column=8, value=better).font = body
        for col in range(1, 9):
            kr.cell(row=r, column=col).border = thin
    r = r0 + len(KEY_METRICS) + 1
    kr.cell(row=r, column=1, value="Ratios are plain divisions. For latency, lower is better, so a ratio below 1 "
            "means the first tier answers faster.").font = note_font

    r += 2
    kr.cell(row=r, column=1, value="Tiers").font = Font(name=F, bold=True, size=12)
    r += 1
    header(kr, r, ["Tier", "Device", "Model", "Media", "Link", "Protocol", "Capacity (TB)", "Role"])
    kr.column_dimensions["H"].width = 10
    for h in hardware:
        r += 1
        vals = [h["tier_label"], h["device"], h["model"], h["media"], h["link"], h["protocol"], h["capacity_tb"],
                ROLE[h["tier"]]]
        for j, x in enumerate(vals, 1):
            c = kr.cell(row=r, column=j, value=x)
            c.font, c.border = body, thin
            c.alignment = Alignment(wrap_text=True, vertical="top")
        kr.row_dimensions[r].height = 30
    r += 2
    kr.cell(row=r, column=1, value="Findings").font = Font(name=F, bold=True, size=12)
    for f in FINDINGS:
        r += 1
        c = kr.cell(row=r, column=1, value=f)
        c.font = body
        c.alignment = Alignment(wrap_text=True, vertical="top")
        kr.merge_cells(start_row=r, start_column=1, end_row=r, end_column=8)
        kr.row_dimensions[r].height = 30
    kr.freeze_panes = "A5"

    # --- Charts
    cs = wb.create_sheet("Charts", 1)
    cs["A1"] = "Charts (images of the report figures; the numbers are on Key Results and All Results)"
    cs["A1"].font = title_font
    rowpos = 3
    for k in CHART_ORDER:
        cs.cell(row=rowpos, column=1, value=CH[k]["title"]).font = Font(name=F, bold=True, size=12)
        cs.cell(row=rowpos + 1, column=1, value=CH[k]["sub"]).font = note_font
        img = XLImage(str(CHARTS / f"{k}.png"))
        img.width, img.height = img.width * 0.4, img.height * 0.4
        cs.add_image(img, f"A{rowpos + 2}")
        rowpos += 2 + int(img.height / 20) + 3

    # --- Hardware handled on Key Results; Method sheet
    ms = wb.create_sheet("Method")
    ms.column_dimensions["A"].width = 130
    ms["A1"] = "How this was measured"
    ms["A1"].font = title_font
    r = 3
    for item in METHOD:
        c = ms.cell(row=r, column=1, value=item)
        c.font, c.alignment = body, Alignment(wrap_text=True, vertical="top")
        r += 1
    r += 1
    ms.cell(row=r, column=1, value="Limits of these numbers").font = Font(name=F, bold=True, size=12)
    for item in CAVEATS:
        r += 1
        c = ms.cell(row=r, column=1, value=item)
        c.font, c.alignment = body, Alignment(wrap_text=True, vertical="top")
    r += 2
    ms.cell(row=r, column=1, value="Tests").font = Font(name=F, bold=True, size=12)
    for test in TEST_ORDER:
        r += 1
        ms.cell(row=r, column=1, value=f"{test}: {TEST_LABEL[test]}").font = body
    r += 2
    ms.cell(row=r, column=1, value="Scripts: bench/storage-tier-bench.sh (runs fio), bench/build_dataset.py "
            "(summarizes the JSON), bench/build_report.py (this workbook) in the backup-appliance repo.").font = note_font
    wb.save(path)


# ---------------------------------------------------------------- html
INFOGRAPHICS = [
    ("01-tier-overview", "Three storage tiers on one DGX Spark"),
    ("02-sequential-throughput", "Sequential throughput by tier"),
    ("03-iops-and-latency", "Small random I/O: IOPS and latency"),
    ("04-fresh-vs-fragmented", "Why SSD reads slow down after random writes"),
]


def infographic_html():
    """Embed the Nano Banana infographics as 2752 px JPEGs (the 4K PNGs would make a ~36 MB page)."""
    from PIL import Image
    figs = []
    for name, alt in INFOGRAPHICS:
        f = OUT / "infographics" / f"{name}.png"
        if not f.exists():
            continue
        im = Image.open(f).convert("RGB")
        w = 2752
        im = im.resize((w, round(im.height * w / im.width)), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88, optimize=True, progressive=True)
        b64 = base64.b64encode(buf.getvalue()).decode()
        figs.append(f'<figure class="ig"><img src="data:image/jpeg;base64,{b64}" alt="{alt}" loading="lazy" '
                    f'width="{w}" height="{im.height}"></figure>')
    if not figs:
        return ""
    return ('<h2>Infographics</h2><p class="sub">Illustrations of the results above. Drawings are not to scale; '
            'the charts below are. Click an image to view it full screen.</p><div class="igs">' + "".join(figs) +
            '</div><div id="lb" hidden><img alt=""></div>')


def build_html(path):
    esc = lambda s: (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))  # noqa: E731
    tiles = []
    for t, tl in TIERS:
        h = next(x for x in hardware if x["tier"] == t)
        tiles.append(f"""<div class="tile t-{t}"><div class="tile-name">{tl}</div>
<div class="tile-dev">{esc(h['device'])} · {LINK_SHORT[t]}</div>
<div class="tile-big">{v(t,'seq_read_1m','gbps'):.2f} <span>GB/s read</span></div>
<dl><dt>Write</dt><dd>{fmt_mbps(v(t,'seq_write_1m','mbps'))}</dd>
<dt>Random read, under load</dt><dd>{fmt_iops(v(t,'rand_read_4k_q32t4','iops'))} IOPS</dd>
<dt>Read latency, QD1</dt><dd>{fmt_us(v(t,'rand_read_4k_q1t1','lat_mean_us'))}</dd></dl>
<div class="tile-role">{ROLE[t]}</div></div>""")
    key_rows = "".join(
        f"<tr><th scope='row'>{esc(lbl)}</th>" + "".join(f"<td>{fn(v(t, test, f))}</td>" for t, _ in TIERS) + "</tr>"
        for lbl, test, f, fn, _ in KEY_METRICS)
    hw_rows = "".join(
        f"<tr><th scope='row'>{h['tier_label']}</th><td>{esc(h['device'])}</td><td>{esc(h['model'])}</td>"
        f"<td>{h['media']}</td><td>{esc(h['link'])}</td><td>{h['protocol']}</td><td>{h['capacity_tb']}</td>"
        f"<td>{ROLE[h['tier']]}</td></tr>" for h in hardware)
    all_rows = "".join(
        f"<tr><th scope='row'>{s['tier_label']}</th><td class='l'>{esc(s['test_label'])}</td>"
        f"<td>{s['mbps']:,.0f}</td><td>{s['iops']:,.0f}</td><td>{s['lat_mean_us']:,.0f}</td>"
        f"<td>{s['lat_p99_us']:,.0f}</td><td>{s['iops_cv_pct']:.1f}%</td></tr>"
        for t, _ in TIERS for test in TEST_ORDER for s in [S[f"{t}:{test}"]])
    charts = "".join(
        f"""<section class="card{' wide' if k == 'fresh_vs_rand' else ''}"><h3>{CH[k]['title']}</h3>
<p class="sub">{esc(CH[k]['sub'])}</p><figure role="img" aria-label="{esc(CH[k]['title'])}">{CH[k]['svg']}</figure>
{f"<p class='note'>{esc(CH[k]['note'])}</p>" if 'note' in CH[k] else ''}</section>""" for k in CHART_ORDER)
    li = lambda items: "".join(f"<li>{esc(x)}</li>" for x in items)  # noqa: E731
    html = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{NAME}</title>
<style>
:root{{--ink:#191919;--ink2:#666;--line:#e6e6e6;--bg:#f6f6f4;--card:#fff;--plat:#5b6b8c;--gold:#b8860b;--silver:#8a8f98}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Arial,sans-serif}}
.wrap{{max-width:1120px;margin:0 auto;padding:32px 20px 60px}}
h1{{font-size:28px;margin:0 0 4px}}h2{{font-size:20px;margin:36px 0 12px}}h3{{font-size:16px;margin:0 0 2px}}
.meta{{color:var(--ink2);margin:0 0 18px}}.lede{{font-size:17px;max-width:62em}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px;margin:20px 0}}
.tile{{background:var(--card);border-radius:10px;padding:16px 18px;border-top:4px solid var(--plat)}}
.t-gold{{border-top-color:var(--gold)}}.t-silver{{border-top-color:var(--silver)}}
.tile-name{{font-weight:700;font-size:18px}}.tile-dev{{color:var(--ink2);font-size:13px}}
.tile-big{{font-size:30px;font-weight:700;margin:8px 0}}.tile-big span{{font-size:14px;font-weight:400;color:var(--ink2)}}
dl{{display:grid;grid-template-columns:auto auto;gap:2px 12px;margin:0;font-size:14px}}dt{{color:var(--ink2)}}dd{{margin:0;text-align:right;font-variant-numeric:tabular-nums}}
.tile-role{{margin-top:10px;font-size:13px;color:var(--ink2);border-top:1px solid var(--line);padding-top:8px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(480px,1fr));gap:14px}}
.card{{background:var(--card);border-radius:10px;padding:16px 18px}}.card.wide{{grid-column:1/-1}}
.sub{{color:var(--ink2);font-size:13px;margin:0 0 8px}}.note{{font-size:13.5px;color:var(--ink2)}}
figure{{margin:0}}figure svg{{width:100%;height:auto;display:block}}.wide figure{{max-width:760px}}
.tw{{overflow-x:auto;background:var(--card);border-radius:10px;padding:6px 10px}}
table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:7px 10px;border-bottom:1px solid var(--line);white-space:nowrap}}
thead th{{text-align:right;color:var(--ink2);font-weight:600;font-size:12.5px}}thead th:first-child,thead th.l{{text-align:left}}
td{{text-align:right;font-variant-numeric:tabular-nums}}td.l,tbody th{{text-align:left}}tbody th{{font-weight:600}}
ul.f li{{margin-bottom:6px;max-width:62em}}
.igs{{display:grid;gap:16px}}.ig{{margin:0;background:var(--card);border-radius:10px;overflow:hidden;cursor:zoom-in}}.ig img{{width:100%;height:auto;display:block}}
#lb{{position:fixed;inset:0;background:rgba(10,14,28,.92);display:flex;align-items:center;justify-content:center;z-index:9;cursor:zoom-out;padding:12px}}#lb[hidden]{{display:none}}#lb img{{max-width:100%;max-height:100%}}
@media (max-width:560px){{.grid{{grid-template-columns:1fr}}}}
@media print{{body{{background:#fff}}.card,.tile,.tw{{break-inside:avoid;border:1px solid var(--line)}}}}
</style></head><body><div class="wrap">
<h1>DGX Spark storage tier performance</h1>
<p class="meta">Platinum, Gold and Silver tiers · measured December 13, 2026 · fio 3.36, direct I/O · mean of 5 rounds per test</p>
<p class="lede">{esc(TAKEAWAY)}</p>
<div class="tiles">{''.join(tiles)}</div>
<h2>Key results</h2>
<div class="tw"><table><thead><tr><th>Metric</th><th>Platinum</th><th>Gold</th><th>Silver</th></tr></thead><tbody>{key_rows}</tbody></table></div>
<h2>Findings</h2><ul class="f">{li(FINDINGS)}</ul>
{infographic_html()}
<h2>Charts</h2><div class="grid">{charts}</div>
<h2>Hardware</h2>
<div class="tw"><table><thead><tr><th>Tier</th><th class="l">Device</th><th class="l">Model</th><th class="l">Media</th><th class="l">Link</th><th class="l">Protocol</th><th>Capacity (TB)</th><th class="l">Role</th></tr></thead>
<tbody>{hw_rows.replace("<td>", "<td class='l'>").replace("<td class='l'>4.1", "<td>4.1").replace("<td class='l'>4.0", "<td>4.0").replace("<td class='l'>8.0", "<td>8.0")}</tbody></table></div>
<h2>All results</h2>
<p class="sub">Mean of 5 rounds (4 for sequential read after random writes). Variation is the coefficient of variation of IOPS across the rounds.</p>
<div class="tw"><table><thead><tr><th>Tier</th><th class="l">Test</th><th>MB/s</th><th>IOPS</th><th>Mean latency (µs)</th><th>p99 latency (µs)</th><th>Variation</th></tr></thead><tbody>{all_rows}</tbody></table></div>
<h2>How this was measured</h2><ul class="f">{li(METHOD)}</ul>
<h2>Limits of these numbers</h2><ul class="f">{li(CAVEATS)}</ul>
</div>
<script>
(function(){{var lb=document.getElementById('lb');if(!lb)return;var im=lb.querySelector('img');
document.querySelectorAll('.ig img').forEach(function(i){{i.addEventListener('click',function(){{im.src=i.src;im.alt=i.alt;lb.hidden=false;}});}});
lb.addEventListener('click',function(){{lb.hidden=true;}});document.addEventListener('keydown',function(e){{if(e.key==='Escape')lb.hidden=true;}});}})();
</script></body></html>"""
    path.write_text(html)


# ---------------------------------------------------------------- docx content
def build_docx_content(path):
    content = {
        "name": NAME,
        "takeaway": TAKEAWAY,
        "findings": FINDINGS,
        "method": METHOD,
        "caveats": CAVEATS,
        "key": {"cols": ["Metric", "Platinum", "Gold", "Silver"],
                "rows": [[lbl] + [fn(v(t, test, f)) for t, _ in TIERS] for lbl, test, f, fn, _ in KEY_METRICS]},
        "hardware": {"cols": ["Tier", "Device", "Model", "Media", "Link", "Size", "Role"],
                     "rows": [[h["tier_label"], h["device"], h["model"], h["media"],
                               f"{h['link']} ({h['protocol']})", f"{h['capacity_tb']} TB", ROLE[h["tier"]]]
                              for h in hardware]},
        "all": {"cols": ["Tier", "Test", "MB/s", "IOPS", "Mean lat. (µs)", "p99 lat. (µs)", "Variation"],
                "rows": [[s["tier_label"], s["test_label"], f"{s['mbps']:,.0f}", f"{s['iops']:,.0f}",
                          f"{s['lat_mean_us']:,.0f}", f"{s['lat_p99_us']:,.0f}", f"{s['iops_cv_pct']:.1f}%"]
                         for t, _ in TIERS for test in TEST_ORDER for s in [S[f"{t}:{test}"]]]},
        "charts": [{"file": str(CHARTS / f"{k}.png"), "title": CH[k]["title"], "sub": CH[k]["sub"],
                    "note": CH[k].get("note")} for k in CHART_ORDER],
    }
    path.write_text(json.dumps(content, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    build_xlsx(OUT / f"{NAME}.xlsx")
    build_html(OUT / f"{NAME}.html")
    build_docx_content(OUT / "docx_content.json")
    print("wrote", *sorted(p.name for p in OUT.iterdir()))
