#!/usr/bin/env python3
"""Nano Banana Pro infographics of the storage tier benchmark (exact numbers supplied in each prompt).
Run with the service venv: /home/adam/projects/services/google/.venv/bin/python make_infographics.py [name ...]"""
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from nanobanana import NanoBanana

OUT = Path(__file__).resolve().parent / "report" / "infographics"
STYLE = (
    "Style: premium technical infographic, 16:9 landscape, clean white background, flat vector illustration with "
    "subtle depth. Tier colors are fixed: Platinum = cool silver-blue platinum (#5B6B8C accents), Gold = warm gold "
    "(#C9971C), Silver = light gray silver (#8A8F98). Dark navy (#1F2A44) headings, clean modern sans-serif type, "
    "generous whitespace, thin lines, minimalist line icons. Render every number and label EXACTLY as written in "
    "quotes below, spelled exactly, and add no other numbers, statistics, logos or brand names. No watermark text."
)
FOOT = ('Small footer text at the bottom: "DGX Spark storage tiers · fio 3.36, direct I/O · mean of 5 rounds · '
        'December 13, 2026"')

PROMPTS = {
    "01-tier-overview": f"""Infographic titled "Three Storage Tiers on One DGX Spark".
Subtitle: "Where each tier fits, and how fast it is".
Layout: three tall columns side by side, left to right, each topped by a large tier badge and an illustration of the drive.
Column 1, badge "PLATINUM", illustration of a small M.2 NVMe SSD inside a compact gold-colored desktop AI computer.
  Lines: "Internal 4 TB NVMe" / "PCIe Gen5 x4" / big number "13.2 GB/s" with label "sequential read" / "1.46M IOPS" with label "random 4K read under load" / "211 µs" with label "read latency, one request at a time" / role tag "Working tier".
Column 2, badge "GOLD", illustration of a slim portable external SSD connected by a USB-C cable.
  Lines: "Micron X10 4 TB NVMe Drive" / "USB 20 Gbps" / big number "1.47 GB/s" with label "sequential read" / "52.9K IOPS" with label "random 4K read under load" / "162 µs" with label "read latency, one request at a time" / role tag "Fast external tier".
Column 3, badge "SILVER", illustration of a desktop external hard drive with a spinning platter visible in a cutaway.
  Lines: "Seagate 8 TB HDD" / "USB 5 Gbps" / big number "0.20 GB/s" with label "sequential read" / "341 IOPS" with label "random 4K read under load" / "8.6 ms" with label "read latency, one request at a time" / role tag "Backup tier".
Below the three columns, a horizontal arrow from Platinum and Gold into Silver labeled "Nightly snapshots: Platinum + Gold → Silver".
{FOOT}
{STYLE}""",

    "02-sequential-throughput": f"""Infographic titled "Sequential Throughput by Tier".
Subtitle: "Large 1 MiB reads and writes, 16 requests in flight".
Visual metaphor: three horizontal data pipes of very different widths flowing left to right, one per tier, stacked top to bottom, with glowing data streams inside. Pipe thickness must show the speed difference dramatically: the Platinum pipe is very thick (about 40% of the image height); the Gold pipe is a thin pipe about one ninth as thick as Platinum; the Silver pipe is a hair-thin line about one seventh as thick as Gold.
Each pipe has its tier name in large bold type directly above its left end: "Platinum", "Gold", "Silver" (all three names must appear). Each pipe has two labeled readouts at its right end:
  Platinum pipe: "Read 13,239 MB/s" and "Write 3,838 MB/s", with link label "PCIe Gen5 x4".
  Gold pipe: "Read 1,471 MB/s" and "Write 1,309 MB/s", with link label "USB 20 Gbps".
  Silver pipe: "Read 198 MB/s" and "Write 176 MB/s", with link label "USB 5 Gbps".
Right side callout box with two lines: "Platinum reads 9× faster than Gold" and "Platinum reads 67× faster than Silver".
{FOOT}
{STYLE}""",

    "03-iops-and-latency": f"""Infographic titled "Small Random I/O: IOPS and Latency".
Subtitle: "4K blocks. Under load = 4 jobs × 32 requests. Queue depth 1 = one request at a time."
Layout: two panels side by side.
Left panel heading "Random 4K under load (IOPS)": a horizontal logarithmic ladder with tick labels "100", "1K", "10K", "100K", "1M". Three tier markers placed on it with labels:
  Platinum: "1.46M read" and "452K write".
  Gold: "52.9K read" and "67.8K write".
  Silver: "341 read" and "290 write".
  Caption under the left panel: "Platinum handles about 28× more random reads than Gold under load".
Right panel heading "One request at a time (mean latency)": three stopwatch icons in a row, one per tier, each with two readouts:
  Platinum stopwatch: "Read 211 µs" and "Write 207 µs".
  Gold stopwatch: "Read 162 µs" and "Write 47 µs".
  Silver stopwatch: "Read 8.6 ms" and "Write 3.3 ms".
  Caption under the right panel: "Gold answers single requests fastest; the hard drive is about 50× slower".
  Each tier name appears once, above its stopwatch. No text below the stopwatches except the caption.
Place each marker on the log ladder at its true value: Silver between 100 and 1K, closer to 100 (341); Gold between 10K and 100K (52.9K); Platinum just past 1M (1.46M).
{FOOT}
{STYLE}""",

    "04-fresh-vs-fragmented": f"""Infographic titled "Why SSD Reads Slow Down After Random Writes".
Subtitle: "Sequential read of the same 16 GiB file, before and after 4K random writes over it".
Top band: a wordless explanatory illustration in three parts (draw these, do not write these descriptions as text).
  Part 1, the only text is the label "Fresh file" plus the caption "Blocks sit in order, so the SSD reads them in long runs": draw data blocks in neat contiguous rows on flash chips.
  Part 2, the only text is the label "After random writes" plus the caption "Blocks are scattered, so the SSD gathers them piece by piece": draw the same blocks scattered across the flash chips with small arrows between them.
  Part 3, the only text is the label "Hard drive" plus the caption "Overwrites in place, so the layout stays the same": draw a hard drive platter.
Bottom band: three before-and-after comparison cards, one per tier, each with two bars whose heights are proportional within the card. Platinum and Gold cards carry a small "SSD" chip icon; the Silver card carries a small hard-drive (spinning disk) icon labeled "HDD", never "SSD":
  Platinum card: "Fresh 13,239 MB/s" → "After random writes 1,705 MB/s".
  Gold card: "Fresh 1,471 MB/s" → "After random writes 676 MB/s".
  Silver card: "Fresh 198 MB/s" → "After random writes 192 MB/s".
Takeaway line at the bottom: "Real workloads mix both, so a busy SSD tier reads somewhere between the two bars."
{FOOT}
{STYLE}""",
}

if __name__ == "__main__":
    names = sys.argv[1:] or list(PROMPTS)
    nb = NanoBanana()

    def run(n):
        p = nb.generate(PROMPTS[n], output_path=str(OUT / f"{n}.png"), aspect_ratio="16:9", resolution="4K")
        return n, p

    with ThreadPoolExecutor(4) as ex:
        for n, p in ex.map(run, names):
            print(n, p)
