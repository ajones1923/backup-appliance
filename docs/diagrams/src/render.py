"""Render the diagram HTML files to 2400x1350 PNGs: python3 render.py physical logical combined"""
import pathlib
import sys
from playwright.sync_api import sync_playwright
D = pathlib.Path(__file__).resolve().parent.parent
NAMES = {"physical": "1 - Backup Appliance - Physical Architecture",
         "logical": "2 - Backup Appliance - Logical Architecture",
         "combined": "3 - Backup Appliance - Physical and Logical Architecture"}
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1200, "height": 675}, device_scale_factor=2)
    for k in sys.argv[1:]:
        pg.goto((D / f"{k}.html").as_uri())
        pg.wait_for_timeout(400)
        out = D / f"{NAMES[k]}.png"
        pg.screenshot(path=str(out))
        print(out)
    b.close()
