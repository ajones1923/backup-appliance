# bench: Storage Tier Benchmark

`storage-tier-bench.sh` runs the same fio suite (sequential 1 MiB, random 4 KiB at queue depth 1 and 32×4) on each tier, several rounds, with O_DIRECT, after waiting for quiet disk I/O. `summarize.py` and `build_dataset.py` turn the fio JSON into `page/data/*.json`, which the portal's Insights page uses to compare live throughput with what each drive measured.

Edit the `TIERS` list at the top of the script for your drives. Results (`results/`, `report/`, `page/data/`) are machine-specific and are not committed.
