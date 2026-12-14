#!/usr/bin/env python3
"""Average the fio rounds written by storage-tier-bench.sh.

Usage: summarize.py <results_dir>
Writes <results_dir>/summary.json and prints a Markdown report.
Throughput is decimal (MB/s = 10^6 bytes/s, GB/s = 10^9), as drive vendors quote it.
"""
import json
import re
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

TIER_LABELS = {
    "platinum": "Platinum · Internal 4 TB NVMe",
    "gold": "Gold · Micron X10 4 TB NVMe Drive",
    "silver": "Silver · Seagate 8 TB HDD",
}
FILE_RE = re.compile(r"^r(\d+)_(platinum|gold|silver)_(.+)\.json$")


def pct(lat: dict, key: str) -> float | None:
    p = lat.get("percentile") or {}
    for k, v in p.items():
        if abs(float(k) - float(key)) < 1e-6:
            return v / 1000.0  # ns -> us
    return None


def extract(job: dict, direction: str) -> dict:
    d = job[direction]
    lat = d.get("lat_ns") or {}
    clat = d.get("clat_ns") or {}
    src = lat if lat.get("percentile") else clat
    return {
        "mbps": d["bw_bytes"] / 1e6,
        "iops": d["iops"],
        "lat_mean_us": (lat.get("mean") or clat.get("mean") or 0) / 1000.0,
        "lat_p50_us": pct(src, "50"),
        "lat_p99_us": pct(src, "99"),
        "lat_p999_us": pct(src, "99.9"),
    }


def agg(values: list[float]) -> dict:
    values = [v for v in values if v is not None]
    if not values:
        return {}
    mean = st.fmean(values)
    return {
        "mean": mean,
        "min": min(values),
        "max": max(values),
        "cv_pct": (st.stdev(values) / mean * 100) if len(values) > 1 and mean else 0.0,
        "n": len(values),
    }


def main(results: Path):
    runs = defaultdict(list)          # (tier, test) -> [metrics per round]
    for f in sorted(results.glob("r*_*.json")):
        m = FILE_RE.match(f.name)
        if not m:
            continue
        _, tier, test = m.groups()
        try:
            data = json.loads(f.read_text())
        except Exception:
            continue
        job = data["jobs"][0]
        direction = "write" if "write" in test else "read"
        runs[(tier, test)].append(extract(job, direction))

    summary = {}
    for (tier, test), rows in runs.items():
        summary.setdefault(tier, {})[test] = {
            k: agg([r[k] for r in rows]) for k in rows[0]
        }
    facts = {}
    if (results / "facts.json").exists():
        facts = json.loads((results / "facts.json").read_text())
    (results / "summary.json").write_text(json.dumps({"facts": facts, "results": summary}, indent=2))

    def g(tier, test, metric, field="mean"):
        return summary.get(tier, {}).get(test, {}).get(metric, {}).get(field)

    def f(v, fmt):
        return "—" if v is None else format(v, fmt)

    tiers = [t for t in ("platinum", "gold", "silver") if t in summary]
    n = max((g(t, "seq_read_1m", "mbps", "n") or 0) for t in tiers) if tiers else 0
    print(f"# DGX Spark storage tiers: fio results (mean of {n} rounds)\n")
    if facts:
        print("| Tier | Device | Link |")
        print("|---|---|---|")
        for t in tiers:
            d = facts["tiers"].get(t, {})
            drv = f", {d['usb_driver']}" if d.get("usb_driver") else ""
            print(f"| {TIER_LABELS[t]} | {d.get('model', '')} | {d.get('link', '')}{drv} |")
        print()
    print("| Metric | " + " | ".join(TIER_LABELS[t].split(" · ")[0] for t in tiers) + " |")
    print("|---|" + "---|" * len(tiers))
    rows = [
        ("Sequential read, 1 MiB QD16 (MB/s)", "seq_read_1m", "mbps", ",.0f"),
        ("Sequential write, 1 MiB QD16 (MB/s)", "seq_write_1m", "mbps", ",.0f"),
        ("Random read 4K, QD32×4 (IOPS)", "rand_read_4k_q32t4", "iops", ",.0f"),
        ("Random write 4K, QD32×4 (IOPS)", "rand_write_4k_q32t4", "iops", ",.0f"),
        ("Random read 4K, QD32×4 mean latency (µs)", "rand_read_4k_q32t4", "lat_mean_us", ",.0f"),
        ("Random read 4K, QD1 (IOPS)", "rand_read_4k_q1t1", "iops", ",.0f"),
        ("Random write 4K, QD1 (IOPS)", "rand_write_4k_q1t1", "iops", ",.0f"),
        ("Random read 4K, QD1 latency mean (µs)", "rand_read_4k_q1t1", "lat_mean_us", ",.1f"),
        ("Random read 4K, QD1 latency p99 (µs)", "rand_read_4k_q1t1", "lat_p99_us", ",.1f"),
        ("Random read 4K, QD1 latency p99.9 (µs)", "rand_read_4k_q1t1", "lat_p999_us", ",.1f"),
        ("Random write 4K, QD1 latency mean (µs)", "rand_write_4k_q1t1", "lat_mean_us", ",.1f"),
        ("Random write 4K, QD1 latency p99 (µs)", "rand_write_4k_q1t1", "lat_p99_us", ",.1f"),
    ]
    for label, test, metric, fmt in rows:
        print(f"| {label} | " + " | ".join(f(g(t, test, metric), fmt) for t in tiers) + " |")
    print()
    print("Run-to-run variation (coefficient of variation across rounds):\n")
    print("| Test | " + " | ".join(TIER_LABELS[t].split(" · ")[0] for t in tiers) + " |")
    print("|---|" + "---|" * len(tiers))
    for label, test, metric in [("Seq read", "seq_read_1m", "mbps"), ("Seq write", "seq_write_1m", "mbps"),
                                ("Rand read QD32×4", "rand_read_4k_q32t4", "iops"),
                                ("Rand write QD32×4", "rand_write_4k_q32t4", "iops"),
                                ("Rand read QD1", "rand_read_4k_q1t1", "iops")]:
        print(f"| {label} | " + " | ".join(f(g(t, test, metric, 'cv_pct'), '.1f') + "%" for t in tiers) + " |")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
