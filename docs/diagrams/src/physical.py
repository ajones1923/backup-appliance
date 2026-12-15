from common import TIERS, card, cloud, hdd, laptop, legend, page, spark, ssd

M = {  # fio, Dec 13 2026, mean of 5 rounds (bench/page/data/tier_summary.json)
    "platinum": [("Sequential read", "13.2 GB/s"), ("Sequential write", "3.8 GB/s"),
                 ("Random 4K read", "1.46M IOPS"), ("Read latency", "211 µs")],
    "gold": [("Sequential read", "1.47 GB/s"), ("Sequential write", "1.31 GB/s"),
             ("Random 4K read", "53K IOPS"), ("Read latency", "162 µs")],
    "silver": [("Sequential read", "198 MB/s"), ("Sequential write", "176 MB/s"),
               ("Random 4K read", "341 IOPS"), ("Read latency", "8.6 ms")],
}
G, S, C, A = TIERS["gold"][0], TIERS["silver"][0], TIERS["copper"][0], TIERS["app"][0]

svg = []
# links (drawn first, under the hardware)
svg.append(f'<path d="M 455 345 C 540 325, 590 285, 668 272" stroke="{G}" stroke-width="5" fill="none" filter="url(#glow)" stroke-linecap="round"/>')
svg.append(f'<path d="M 455 375 C 540 400, 590 455, 668 466" stroke="{S}" stroke-width="5" fill="none" filter="url(#glow)" stroke-linecap="round"/>')
svg.append(f'<path d="M 455 360 L 1000 360" stroke="{C}" stroke-width="2" fill="none" stroke-dasharray="6 5"/>')
svg.append('<path d="M 150 360 L 375 360" stroke="#9AA0AC" stroke-width="2" fill="none"/>')
svg.append(laptop(105, 330, 1.0))
svg.append(spark(415, 322, 1.0, "sp1"))
svg.append(ssd(690, 262, 1.15))
svg.append(hdd(690, 452, 1.1))
svg.append(cloud(1090, 236, 0.85))

html = []
html.append(card("app", 300, 150, 240, 70, "NVIDIA DGX Spark",
                 ["GB10 Grace Blackwell Superchip", "20 Arm cores, 128 GB unified memory",
                  "NVIDIA DGX OS, runs the Backup Appliance"]))
html.append(card("platinum", 290, 448, 270, 128, "Platinum: Internal NVMe",
                 ["Samsung 4 TB, PCIe Gen5 x4", "Live data: home folder, projects · 2.0 TB used"],
                 M["platinum"]))
html.append(card("gold", 760, 150, 220, 140, "Gold: Micron X10 Pro SSD",
                 ["4 TB external, USB-C", "Live data: AI factories · 1.6 TB used"], M["gold"]))
html.append(card("silver", 760, 392, 220, 140, "Silver: Seagate 8 TB HDD",
                 ["Backup Plus Hub, external, USB", "Nightly snapshots of Platinum + Gold"], M["silver"]))
html.append(f'<div class="pill" style="left:520px;top:276px;border-color:{G};color:{G}">20 Gbps USB</div>')
html.append(f'<div class="pill" style="left:526px;top:432px;border-color:{S};color:{S}">5 Gbps USB</div>')
html.append(f'<div class="lbl" style="left:790px;top:342px;color:{C};font-weight:600">Over the Internet, Encrypted</div>')
html.append('<div class="lbl" style="left:182px;top:344px">LAN or Tailscale</div>')
html.append('<div class="abs" style="left:40px;top:405px;width:140px;text-align:center;font-size:12.5px;font-weight:700">Browser or Phone</div>'
            '<div class="abs" style="left:40px;top:423px;width:140px;text-align:center;font-size:10.5px;color:#4A5160">Backup Manager, port 8580</div>')
html.append('<div class="abs" style="left:1000px;top:150px;width:180px;text-align:center;font-size:14px;font-weight:700">Off the Desk</div>')
html.append(card("copper", 1000, 290, 180, 128, "Copper: Google Drive",
                 ["5 TB plan", "restic: encrypted on the Spark before upload",
                  "Upload capped at 8 MiB/s, about 720 GB/day"], tag="Designed",
                 style="text-align:left"))
# bottom strip
html.append(card("app", 40, 590 - 6, 360, 30, "", [],
                 extra='<div style="font-size:11.5px;margin-top:-2px"><b>Mounted by UUID:</b> a drive keeps its place on any USB port</div>',
                 style="padding:6px 12px"))
html.append(card("silver", 420, 584, 360, 30, "", [],
                 extra='<div style="font-size:11.5px;margin-top:-2px"><b>Local Backup:</b> 30 nights, unchanged files hard-linked</div>',
                 style="padding:6px 12px"))
html.append(card("copper", 800, 584, 380, 30, "", [],
                 extra='<div style="font-size:11.5px;margin-top:-2px"><b>Offsite:</b> the provider only ever stores encrypted data</div>',
                 style="padding:6px 12px"))
html.append(legend(628))
html.append('<div class="foot" style="top:652px">Measured Dec 13, 2026 with fio: direct I/O, mean of 5 rounds; latency = one 4 KiB read at a time. '
            'Copper is designed, not yet connected.</div>')

open("../physical.html", "w").write(page("Backup Appliance: Physical Architecture",
                                         "One NVIDIA DGX Spark, Three Storage Tiers, One Encrypted Offsite Copy",
                                         "".join(html), "".join(svg)))
print("ok")
