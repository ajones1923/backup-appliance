# DGX Spark storage tiers: fio results (mean of 5 rounds)

| Tier | Device | Link |
|---|---|---|
| Platinum · Internal 4 TB NVMe | SAMSUNG MZALC4T0HBL1-00B07 | PCIe 32.0 GT/s PCIe x4 (max 32.0 GT/s PCIe x4) |
| Gold · Micron X10 4 TB NVMe Drive | CT4000X10PROSSD9 | USB 3.2 Gen 2x2 (20 Gbps), uas |
| Silver · Seagate 8 TB HDD | Backup+ Hub BK | USB 3.2 Gen 1 (5 Gbps), uas |

| Metric | Platinum | Gold | Silver |
|---|---|---|---|
| Sequential read, 1 MiB QD16 (MB/s) | 4,094 | 835 | 191 |
| Sequential write, 1 MiB QD16 (MB/s) | 3,838 | 1,309 | 176 |
| Random read 4K, QD32×4 (IOPS) | 1,459,417 | 52,947 | 341 |
| Random write 4K, QD32×4 (IOPS) | 452,206 | 67,756 | 290 |
| Random read 4K, QD32×4 mean latency (µs) | 88 | 2,417 | 381,047 |
| Random read 4K, QD1 (IOPS) | 4,733 | 6,143 | 116 |
| Random write 4K, QD1 (IOPS) | 4,831 | 21,265 | 301 |
| Random read 4K, QD1 latency mean (µs) | 210.9 | 162.5 | 8,620.8 |
| Random read 4K, QD1 latency p99 (µs) | 328.9 | 278.1 | 14,981.5 |
| Random read 4K, QD1 latency p99.9 (µs) | 1,718.7 | 466.9 | 22,780.3 |
| Random write 4K, QD1 latency mean (µs) | 206.7 | 46.8 | 3,322.4 |
| Random write 4K, QD1 latency p99 (µs) | 324.8 | 135.3 | 13,539.7 |

Run-to-run variation (coefficient of variation across rounds):

| Test | Platinum | Gold | Silver |
|---|---|---|---|
| Seq read | 130.5% | 42.5% | 1.2% |
| Seq write | 25.6% | 1.7% | 0.3% |
| Rand read QD32×4 | 6.7% | 0.1% | 13.9% |
| Rand write QD32×4 | 13.0% | 0.7% | 1.5% |
| Rand read QD1 | 1.1% | 1.2% | 1.2% |
