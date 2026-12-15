from math import log10

from common import TIERS, card, cloud, hdd, legend, page, spark, ssd

P, G, S, C, A = (TIERS[k][0] for k in ("platinum", "gold", "silver", "copper", "app"))
svg, html = [], []

# ---------- side labels ----------
for txt, y0, y1 in (("Logical", 150, 372), ("Physical", 384, 512)):
    html.append(f'<div class="abs" style="left:24px;top:{y0}px;width:26px;height:{y1 - y0}px;border-radius:7px;'
                f'background:#263043;color:#fff;display:flex;align-items:center;justify-content:center">'
                f'<div style="transform:rotate(-90deg);font-weight:700;font-size:13px;white-space:nowrap">{txt}</div></div>')
svg.append('<line x1="62" y1="378" x2="1176" y2="378" stroke="#D5D9E0" stroke-width="1.2"/>')

# ---------- logical: live data -> appliance -> Silver -> Copper ----------
def head(x, w, t):
    html.append(f'<div class="abs" style="left:{x}px;top:150px;width:{w}px;text-align:center;font-weight:700;font-size:13.5px">{t}</div>')

head(64, 200, "Live Data")
html.append(card("platinum", 64, 172, 200, 78, "Platinum: Internal NVMe", ["Home folder, projects", "2.0 TB of 4 TB used"]))
html.append(card("gold", 64, 260, 200, 78, "Gold: Micron X10 SSD", ["AI factories", "1.6 TB of 4 TB used"]))

head(300, 330, "Backup Appliance on the DGX Spark")
rows = [("Nightly at 02:00", "backup.sh: rsync --link-dest, one folder per tier"),
        ("Guarantees", "atomic snapshots, one drive lock, config validation"),
        ("Retention", "30 nights + pinned; space guard keeps 10% free"),
        ("Access", "Backup Manager on port 8580 · recover.sh for a new Spark")]
inner = "".join(f'<div style="display:flex;gap:8px;font-size:10.6px;padding:3px 0;border-top:{"none" if i == 0 else "1px solid #E3E6EC"}">'
                f'<b style="flex:none;width:92px">{a}</b><span style="color:#4A5160">{b}</span></div>'
                for i, (a, b) in enumerate(rows))
html.append(card("app", 300, 172, 330, 166, "", [], extra=inner, style="padding:8px 12px"))

head(666, 220, "Local Backup")
html.append(card("silver", 666, 172, 220, 166, "Silver: Seagate 8 TB HDD",
                 ["One complete folder per night", "Unchanged files hard-linked", "_system/: jobs, mounts, services",
                  "RECOVERY.md + recover.sh on the drive", "Full copy: about 2.4 TB (30%)"]))

head(922, 250, "Off the Desk")
html.append(card("copper", 922, 172, 250, 166, "Copper: Google Drive", [
    "restic: encrypted on the Spark", "Daily, after the local backup", "14 daily, 8 weekly, 12 monthly",
    "Upload capped at 8 MiB/s", "Restore with the Copper password"], tag="Designed"))

def arrow(x1, y1, x2, y2, col, dash=False, w=2.2):
    d = ' stroke-dasharray="6 4"' if dash else ""
    svg.append(f'<line x1="{x1}" y1="{y1}" x2="{x2 - 7}" y2="{y2}" stroke="{col}" stroke-width="{w}"{d}/>'
               f'<polygon points="{x2},{y2} {x2 - 9},{y2 - 5} {x2 - 9},{y2 + 5}" fill="{col}"/>')

arrow(266, 211, 298, 211, P)
arrow(266, 299, 298, 299, G)
arrow(632, 240, 664, 240, S, w=3)
arrow(888, 240, 920, 240, C, dash=True)
html.append(f'<div class="lbl" style="left:633px;top:222px;font-size:9.5px;color:{S};font-weight:700">nightly</div>')
html.append(f'<div class="lbl" style="left:889px;top:222px;font-size:9.5px;color:{C};font-weight:700">daily</div>')
# restore path, back from Silver to live data
svg.append(f'<path d="M 776 340 C 776 366, 700 366, 470 366 L 170 366 L 170 344" stroke="{A}" stroke-width="1.6" '
           f'fill="none" stroke-dasharray="4 4"/><polygon points="170,340 165,349 175,349" fill="{A}"/>')
html.append(f'<div class="lbl" style="left:390px;top:356px;font-size:10px;background:#fff;padding:0 6px;color:{A};font-weight:600">'
            'Restore: portal (with a safety snapshot first) or recover.sh on a new Spark</div>')

# ---------- physical row ----------
svg.append(f'<path d="M 215 446 Q 320 452 425 446" fill="none" stroke="{G}" stroke-width="5" filter="url(#glow)"/>')
svg.append(f'<path d="M 515 446 Q 628 452 740 446" fill="none" stroke="{S}" stroke-width="5" filter="url(#glow)"/>')
svg.append(f'<path d="M 505 405 C 620 380, 900 380, 1008 428" stroke="{C}" stroke-width="2" fill="none" stroke-dasharray="6 5"/>')
svg.append(ssd(185, 430, 0.85))
svg.append(spark(470, 418, 0.55, "sp2"))
svg.append(hdd(780, 425, 0.78))
svg.append(cloud(1045, 445, 0.7))
for x, w, t, sub in ((105, 160, "Gold", "Micron X10, 4 TB"), (390, 160, "DGX Spark", "Platinum inside: 4 TB NVMe"),
                     (700, 160, "Silver", "Seagate, 8 TB"), (965, 160, "Copper", "Google Drive, 5 TB")):
    html.append(f'<div class="abs" style="left:{x}px;top:484px;width:{w}px;text-align:center;font-size:11.5px;font-weight:700">{t}'
                f'<div style="font-weight:400;font-size:10px;color:#4A5160">{sub}</div></div>')
html.append(f'<div class="pill" style="left:244px;top:418px;border-color:{G};color:{G};font-size:9.5px;padding:2px 9px">20 Gbps USB · 1.6 TB in 52 min</div>')
html.append(f'<div class="pill" style="left:548px;top:418px;border-color:{S};color:{S};font-size:9.5px;padding:2px 9px">5 Gbps USB · full copy ~56 MB/s</div>')
html.append(f'<div class="lbl" style="left:585px;top:398px;font-size:10px;color:{C};font-weight:600">Internet, encrypted</div>')

# ---------- performance strip ----------
TESTS = [("Sequential Read", "MB/s", [13238.8, 1470.6, 197.6], ["13.2 GB/s", "1.47 GB/s", "198 MB/s"]),
         ("Sequential Write", "MB/s", [3838.4, 1308.8, 176.1], ["3.8 GB/s", "1.31 GB/s", "176 MB/s"]),
         ("Random 4K Read", "IOPS", [1459417, 52947, 341], ["1.46M IOPS", "53K IOPS", "341 IOPS"]),
         ("Read Latency, Lower Is Better", "µs", [210.9, 162.5, 8620.8], ["211 µs", "162 µs", "8.6 ms"])]
cols = (P, G, S)
x0, y0, cw = 64, 532, 272
for i, (name, _u, vals, labels) in enumerate(TESTS):
    x = x0 + i * (cw + 8)
    lo, hi = log10(min(vals)) - 0.6, log10(max(vals))
    html.append(f'<div class="abs" style="left:{x}px;top:{y0}px;width:{cw}px;height:74px;border-radius:8px;background:#F1F3F7;padding:5px 9px">'
                f'<div style="font-size:11px;font-weight:700;margin-bottom:3px">{name}</div>'
                + "".join(
                    f'<div style="display:flex;align-items:center;gap:6px;height:16px">'
                    f'<div style="width:{(log10(v) - lo) / (hi - lo) * 150:.0f}px;height:10px;border-radius:3px;background:{c}"></div>'
                    f'<span style="font-size:10px;font-weight:700">{lab}</span></div>'
                    for v, lab, c in zip(vals, labels, cols))
                + "</div>")
html.append('<div class="abs" style="left:64px;top:518px;font-size:10px;color:#7A808C">Measured performance per tier '
            '(fio, direct I/O, mean of 5 rounds; bars on a log scale): Platinum, Gold, Silver</div>')
html.append(legend(612))
html.append('<div class="foot" style="top:637px">Measured Dec 13–14, 2026 on one DGX Spark. Copper is designed, not yet connected.</div>')

open("../combined.html", "w").write(page("Backup Appliance: Physical and Logical Architecture",
                                         "From Live Data to a Nightly Snapshot and an Encrypted Offsite Copy",
                                         "".join(html), "".join(svg)))
print("ok")
