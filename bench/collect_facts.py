#!/usr/bin/env python3
"""Hardware and link facts for each tier's disk, as JSON on stdout.

Usage: collect_facts.py <platinum_dev> <gold_dev> <silver_dev>   (e.g. nvme0n1 sdb sda)
"""
import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path


def sh(*cmd: str) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""


def read(p: Path) -> str:
    try:
        return p.read_text().strip()
    except OSError:
        return ""


def disk_facts(dev: str) -> dict:
    blk = Path("/sys/block") / dev
    info = {"device": f"/dev/{dev}"}
    row = sh("lsblk", "-dno", "MODEL,SIZE,TRAN", f"/dev/{dev}")
    info["model"] = read(blk / "device/model") or row
    info["size_bytes"] = int(read(blk / "size") or 0) * 512
    info["rotational"] = read(blk / "queue/rotational") == "1"
    info["transport"] = sh("lsblk", "-dno", "TRAN", f"/dev/{dev}")
    if dev.startswith("nvme"):
        pci = blk / "device/device"
        info["link"] = (f"PCIe {read(pci / 'current_link_speed')} x{read(pci / 'current_link_width')}"
                        f" (max {read(pci / 'max_link_speed')} x{read(pci / 'max_link_width')})")
        info["link_gbps_raw"] = None
    else:
        real = os.path.realpath(blk)
        # the deepest usb device directory (e.g. 2-1.1) in the sysfs path
        usb = [m for m in re.findall(r"/(\d+-[\d.]+)(?=/)", real)]
        port = usb[-1] if usb else ""
        speed = read(Path("/sys/bus/usb/devices") / port / "speed")
        names = {"5000": "USB 3.2 Gen 1 (5 Gbps)", "10000": "USB 3.2 Gen 2 (10 Gbps)",
                 "20000": "USB 3.2 Gen 2x2 (20 Gbps)", "480": "USB 2.0 (480 Mbps)"}
        info["link"] = names.get(speed, f"USB {speed} Mbps")
        info["usb_port"] = port
        drv = sh("bash", "-c", f"basename $(readlink -f /sys/block/{dev}/device/../../../driver) 2>/dev/null")
        info["usb_driver"] = drv or None   # uas = USB Attached SCSI (queued); usb-storage = BOT
    parts = sh("lsblk", "-nro", "NAME,FSTYPE,LABEL,MOUNTPOINT", f"/dev/{dev}").splitlines()
    info["partitions"] = parts
    return info


def main():
    devs = dict(zip(["platinum", "gold", "silver"], sys.argv[1:4]))
    out = {
        "collected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "host": platform.node(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "fio": sh("fio", "--version"),
        "tiers": {k: disk_facts(v) for k, v in devs.items()},
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
