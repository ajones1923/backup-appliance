# DGX Spark storage tiers: fio results (mean of 5 rounds)

| Tier | Device | Link |
|---|---|---|
| Platinum · Internal 4 TB NVMe | SAMSUNG MZALC4T0HBL1-00B07 | PCIe 32.0 GT/s PCIe x4 (max 32.0 GT/s PCIe x4) |
| Gold · Micron X10 4 TB NVMe Drive | CT4000X10PROSSD9 | USB 3.2 Gen 2x2 (20 Gbps), uas |
| Silver · Seagate 8 TB HDD | Backup+ Hub BK | USB 3.2 Gen 1 (5 Gbps), uas |

| Metric | Platinum | Gold | Silver |
|---|---|---|---|
| Sequential read, 1 MiB QD16 (MB/s) | 13,239 | 1,471 | 198 |
| Sequential write, 1 MiB QD16 (MB/s) | — | — | — |
| Random read 4K, QD32×4 (IOPS) | — | — | — |
| Random write 4K, QD32×4 (IOPS) | — | — | — |
| Random read 4K, QD32×4 mean latency (µs) | — | — | — |
| Random read 4K, QD1 (IOPS) | — | — | — |
| Random write 4K, QD1 (IOPS) | — | — | — |
| Random read 4K, QD1 latency mean (µs) | — | — | — |
| Random read 4K, QD1 latency p99 (µs) | — | — | — |
| Random read 4K, QD1 latency p99.9 (µs) | — | — | — |
| Random write 4K, QD1 latency mean (µs) | — | — | — |
| Random write 4K, QD1 latency p99 (µs) | — | — | — |

Run-to-run variation (coefficient of variation across rounds):

| Test | Platinum | Gold | Silver |
|---|---|---|---|
| Seq read | 0.2% | 0.0% | 0.3% |
| Seq write | —% | —% | —% |
| Rand read QD32×4 | —% | —% | —% |
| Rand write QD32×4 | —% | —% | —% |
| Rand read QD1 | —% | —% | —% |
