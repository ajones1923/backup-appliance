#!/usr/bin/env python3
"""Build the chart page's datasets from the fio runs.

Usage: build_dataset.py <main_results_dir> <fresh_seq_read_dir> <out_dir>

main run:  5 rounds x 3 tiers x 6 tests, round-robin. Its seq_read_1m in rounds 2-5
           ran right after the previous round's 4K random writes, so it is reported
           as "seq_read_1m_after_rand" (round 1, on freshly written data, is left out
           of that average and kept in the per-round rows).
fresh run: seq_read_1m only, 5 rounds, on freshly written (sequential) files.
           Reported as the headline sequential read.

Writes {rows, meta} JSON files: tier_summary.json, tier_rounds.json, tier_hardware.json.
Throughput is decimal MB/s (10^6 bytes/s); latency in microseconds.
"""
import json
import re
import statistics as st
import sys
from pathlib import Path

TIERS = [
    ("platinum", "Platinum", "Internal 4 TB NVMe"),
    ("gold", "Gold", "Micron X10 4 TB NVMe Drive"),
    ("silver", "Silver", "Seagate 8 TB HDD"),
]
TEST_LABELS = {
    "seq_read_1m": "Sequential read, 1 MiB, QD16 (fresh data)",
    "seq_read_1m_after_rand": "Sequential read, 1 MiB, QD16 (after random writes)",
    "seq_write_1m": "Sequential write, 1 MiB, QD16",
    "rand_read_4k_q32t4": "Random read 4K, QD32 x 4 jobs",
    "rand_write_4k_q32t4": "Random write 4K, QD32 x 4 jobs",
    "rand_read_4k_q1t1": "Random read 4K, QD1",
    "rand_write_4k_q1t1": "Random write 4K, QD1",
}
FILE_RE = re.compile(r"^r(\d+)_(platinum|gold|silver)_(.+)\.json$")


def pct(lat: dict, key: float):
    for k, v in (lat.get("percentile") or {}).items():
        if abs(float(k) - key) < 1e-6:
            return round(v / 1000.0, 1)
    return None


def one(path: Path) -> dict:
    job = json.loads(path.read_text())["jobs"][0]
    d = job["write" if "write" in path.name else "read"]
    lat = d.get("lat_ns") or {}
    return {
        "mbps": round(d["bw_bytes"] / 1e6, 1),
        "iops": round(d["iops"], 1),
        "lat_mean_us": round(lat.get("mean", 0) / 1000.0, 1),
        "lat_p50_us": pct(lat, 50),
        "lat_p99_us": pct(lat, 99),
        "lat_p999_us": pct(lat, 99.9),
    }


def load(dirpath: Path, run: str) -> list[dict]:
    rows = []
    for f in sorted(dirpath.glob("r*_*.json")):
        m = FILE_RE.match(f.name)
        if not m:
            continue
        rnd, tier, test = int(m.group(1)), m.group(2), m.group(3)
        if run == "main" and test == "seq_read_1m":
            test = "seq_read_1m_after_rand" if rnd > 1 else "seq_read_1m_round1"
        rows.append({"run": run, "round": rnd, "tier": tier, "test": test, **one(f)})
    return rows


def main(main_dir: Path, fresh_dir: Path, out: Path):
    rounds = load(main_dir, "main") + load(fresh_dir, "fresh")
    out.mkdir(parents=True, exist_ok=True)
    code = Path(__file__).read_text()
    meta = [
        {"label": "build_dataset.py", "value": code, "type": "code", "lang": "python"},
        {"label": "Input", "value": f"fio 3.36 JSON: {main_dir.name} (5 rounds, all tests) and "
                                    f"{fresh_dir.name} (5 rounds, sequential read on fresh files)"},
    ]

    # Per-round rows (every measurement)
    for r in rounds:
        r["tier_label"] = dict((t, l) for t, l, _ in TIERS)[r["tier"]]
    (out / "tier_rounds.json").write_text(json.dumps({"rows": rounds, "meta": meta}, indent=1))

    # Summary: mean / min / max / coefficient of variation over the rounds
    summary = []
    for tier, label, device in TIERS:
        for test, test_label in TEST_LABELS.items():
            rs = [r for r in rounds if r["tier"] == tier and r["test"] == test
                  and (r["run"] == "fresh" if test == "seq_read_1m" else r["run"] == "main")]
            if not rs:
                continue
            row = {"key": f"{tier}:{test}", "tier": tier, "tier_label": label, "device": device,
                   "test": test, "test_label": test_label, "rounds": len(rs)}
            for k in ("mbps", "iops", "lat_mean_us", "lat_p50_us", "lat_p99_us", "lat_p999_us"):
                vals = [r[k] for r in rs if r[k] is not None]
                if not vals:
                    continue
                mean = st.fmean(vals)
                row[k] = round(mean, 1)
                row[f"{k}_min"] = round(min(vals), 1)
                row[f"{k}_max"] = round(max(vals), 1)
                row[f"{k}_cv_pct"] = round(st.stdev(vals) / mean * 100, 1) if len(vals) > 1 and mean else 0.0
            if "mbps" in row:
                row["gbps"] = round(row["mbps"] / 1000, 2)
            summary.append(row)
    (out / "tier_summary.json").write_text(json.dumps({"rows": summary, "meta": meta}, indent=1))

    # Hardware / link facts
    facts = json.loads((main_dir / "facts.json").read_text())
    hw = []
    for tier, label, device in TIERS:
        f = facts["tiers"][tier]
        hw.append({
            "tier": tier, "tier_label": label, "device": device,
            "model": f.get("model", ""),
            "media": "HDD (spinning)" if f.get("rotational") else "NVMe SSD",
            "interface": "Internal PCIe" if f.get("transport") == "nvme" else "External USB",
            "link": f.get("link", "").replace("PCIe 32.0 GT/s PCIe x4 (max 32.0 GT/s PCIe x4)",
                                              "PCIe Gen5 x4 (32 GT/s per lane)"),
            "protocol": "NVMe" if f.get("transport") == "nvme" else (f.get("usb_driver") or "").upper(),
            "capacity_tb": round(f.get("size_bytes", 0) / 1e12, 2),
        })
    hw_meta = meta[:1] + [{"label": "Input", "value": f"{main_dir.name}/facts.json (sysfs, lsblk, fio --version) "
                                                      f"collected {facts.get('collected_at')} on {facts.get('host')}, "
                                                      f"kernel {facts.get('kernel')}"}]
    (out / "tier_hardware.json").write_text(json.dumps({"rows": hw, "meta": hw_meta}, indent=1))
    print(f"wrote {len(summary)} summary rows, {len(rounds)} round rows, {len(hw)} hardware rows to {out}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
