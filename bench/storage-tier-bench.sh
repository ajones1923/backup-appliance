#!/bin/bash
# Storage-tier benchmark for the DGX Spark: Platinum / Gold / Silver.
#
# Waits until disk I/O is quiet, then runs the same fio suite on a scratch file on
# each tier, ROUNDS times, and writes per-run fio JSON plus a summary (mean of the
# rounds) to $OUT. All I/O is O_DIRECT (direct=1), so the 128 GB of unified memory
# page cache does not inflate the numbers. The scratch files are deleted at the end.
#
# Usage: storage-tier-bench.sh [out_dir]
set -uo pipefail

HERE="$(dirname "$(readlink -f "$0")")"
OUT="${1:-$HERE/results/$(date +%Y-%m-%d_%H-%M)}"
ROUNDS="${ROUNDS:-5}"
RUNTIME="${RUNTIME:-20}"      # seconds per test (after RAMP)
RAMP="${RAMP:-3}"
SIZE="${SIZE:-16G}"           # scratch file per tier (large enough to defeat drive caches / short-stroking)
MAX_WAIT="${MAX_WAIT:-14400}" # give up waiting for quiet I/O after 4 h

# name | label | scratch dir | block device | mount that must be present
TIERS=(
  "platinum|Platinum - Internal 4 TB NVMe|/home/adam/.bench-tmp|nvme0n1|/"
  "gold|Gold - Micron X10 4 TB NVMe Drive|/mnt/external/micron-x10/.bench-tmp|LABEL=Micron X10 4 TB|/mnt/external/micron-x10"
  "silver|Silver - Seagate 8 TB HDD|/mnt/external/dgx1-backup/.bench-tmp|LABEL=Seagate 8 TB HDD|/mnt/external/dgx1-backup"
)

# test name | fio args
TESTS=(
  "seq_read_1m|--rw=read --bs=1M --iodepth=16 --numjobs=1"
  "seq_write_1m|--rw=write --bs=1M --iodepth=16 --numjobs=1"
  "rand_read_4k_q32t4|--rw=randread --bs=4k --iodepth=32 --numjobs=4"
  "rand_write_4k_q32t4|--rw=randwrite --bs=4k --iodepth=32 --numjobs=4"
  "rand_read_4k_q1t1|--rw=randread --bs=4k --iodepth=1 --numjobs=1"
  "rand_write_4k_q1t1|--rw=randwrite --bs=4k --iodepth=1 --numjobs=1"
)

ts() { date '+%Y-%m-%d %H:%M:%S'; }
say() { echo "[$(ts)] $*" | tee -a "$OUT/bench.log"; }
mkdir -p "$OUT"

command -v fio >/dev/null || { say "ERROR: fio is not installed (sudo apt-get install -y fio)"; exit 1; }

resolve_dev() { # nvme0n1 | LABEL=... -> kernel disk name (sda, nvme0n1)
  local spec="$1"
  if [[ "$spec" == LABEL=* ]]; then
    local part; part=$(blkid -L "${spec#LABEL=}" 2>/dev/null) || return 1
    lsblk -no PKNAME "$part"
  else
    echo "$spec"
  fi
}

# --- Preflight: every tier mounted and writable ---------------------------------
declare -A DEV
for t in "${TIERS[@]}"; do
  IFS='|' read -r name label dir devspec mnt <<<"$t"
  if [ "$mnt" != "/" ] && ! mountpoint -q "$mnt"; then
    say "ERROR: $label: $mnt is not mounted"; exit 1
  fi
  DEV[$name]=$(resolve_dev "$devspec") || { say "ERROR: $label: cannot find device $devspec"; exit 1; }
  mkdir -p "$dir" && touch "$dir/.w" && rm -f "$dir/.w" || { say "ERROR: $label: $dir not writable"; exit 1; }
done

# --- Hardware / link facts --------------------------------------------------------
python3 "$HERE/collect_facts.py" "${DEV[platinum]}" "${DEV[gold]}" "${DEV[silver]}" > "$OUT/facts.json"

# --- Wait for quiet I/O -----------------------------------------------------------
# Quiet = 3 consecutive 10 s windows where the internal NVMe moves < 20 MB/s and < 300
# IOPS (it hosts live services, so it is never fully silent), each USB drive < 1 MB/s,
# no backup job (rsync / backup.sh / tar of a dump) is running, and we are outside
# the 00:30-04:00 nightly-backup window.
# A backup job counts only if it can actually do I/O: processes in a frozen cgroup
# (docker pause) are ignored. Matches on the process name (comm) and the script
# name in argv, never on the full command line of an unrelated shell.
backup_running() {
  local pid cg
  for pid in $(pgrep -x 'rsync|tar|gzip|pigz' ; pgrep -f '^(/bin/)?(ba)?sh .*(/backup\.sh|backup-milvus\.sh|backup-volumes\.sh)'); do
    cg=$(sed -n 's/^0:://p' "/proc/$pid/cgroup" 2>/dev/null)
    grep -qs '^frozen 1' "/sys/fs/cgroup${cg}/cgroup.events" && continue
    return 0
  done
  return 1
}
sample() { awk -v d="$1" '$3==d {print $4+$8, ($6+$10)*512}' /proc/diskstats; }
say "waiting for quiet I/O on ${DEV[platinum]} ${DEV[gold]} ${DEV[silver]} (max ${MAX_WAIT}s)"
waited=0; quiet=0
while [ "$quiet" -lt 3 ]; do
  declare -A A B
  for n in platinum gold silver; do A[$n]=$(sample "${DEV[$n]}"); done
  sleep 10; waited=$((waited + 10))
  ok=1; line=""
  for n in platinum gold silver; do
    B[$n]=$(sample "${DEV[$n]}")
    read -r io0 by0 <<<"${A[$n]}"; read -r io1 by1 <<<"${B[$n]}"
    iops=$(( (io1 - io0) / 10 )); mbs=$(( (by1 - by0) / 10 / 1000000 ))
    line+="$n=${mbs}MB/s,${iops}iops "
    if [ "$n" = platinum ]; then [ "$mbs" -lt 20 ] && [ "$iops" -lt 300 ] || ok=0
    else [ "$mbs" -lt 1 ] || ok=0; fi
  done
  if backup_running; then ok=0; line+="(backup job running)"; fi
  # ~40 min run: never start where it would collide with the 01:30-02:30 nightly jobs
  now_min=$((10#$(date +%H) * 60 + 10#$(date +%M)))
  if [ "$now_min" -ge 30 ] && [ "$now_min" -lt 240 ]; then ok=0; line+="(00:30-04:00 nightly-backup window)"; fi
  if [ "$ok" = 1 ]; then quiet=$((quiet + 1)); else quiet=0; fi
  echo "[$(ts)] $line quiet=$quiet/3" >> "$OUT/bench.log"
  [ "$waited" -ge "$MAX_WAIT" ] && { say "ERROR: I/O never went quiet within ${MAX_WAIT}s"; exit 2; }
done
say "I/O is quiet: $line"
echo "$line" > "$OUT/baseline_io.txt"

# --- Lay out the scratch files once (not timed) ------------------------------------
for t in "${TIERS[@]}"; do
  IFS='|' read -r name label dir _ _ <<<"$t"
  say "$label: laying out $SIZE scratch file"
  fio --name=layout --filename="$dir/fio.dat" --size="$SIZE" --rw=write --bs=1M \
      --direct=1 --ioengine=libaio --iodepth=16 --output=/dev/null || { say "ERROR: layout failed on $name"; exit 1; }
done

# --- Rounds --------------------------------------------------------------------------
# Round-robin across tiers inside each round, so a burst of background I/O hits one
# sample of each tier rather than all samples of one.
for r in $(seq 1 "$ROUNDS"); do
  for t in "${TIERS[@]}"; do
    IFS='|' read -r name label dir _ _ <<<"$t"
    for spec in "${TESTS[@]}"; do
      test="${spec%%|*}"; args="${spec#*|}"
      # ONLY_TESTS="seq_read_1m ..." runs a subset (e.g. reads on freshly laid-out files)
      if [ -n "${ONLY_TESTS:-}" ] && [[ " $ONLY_TESTS " != *" $test "* ]]; then continue; fi
      say "round $r/$ROUNDS  $name  $test"
      # shellcheck disable=SC2086
      fio --name="$test" --filename="$dir/fio.dat" --size="$SIZE" $args \
          --direct=1 --ioengine=libaio --time_based --runtime="$RUNTIME" --ramp_time="$RAMP" \
          --group_reporting --randrepeat=0 --norandommap \
          --lat_percentiles=1 --percentile_list=50:99:99.9 \
          --output-format=json --output="$OUT/r${r}_${name}_${test}.json" \
        || say "WARN: fio failed: round $r $name $test"
    done
  done
done

# --- Clean up and summarize ----------------------------------------------------------
for t in "${TIERS[@]}"; do
  IFS='|' read -r _ _ dir _ _ <<<"$t"
  rm -f "$dir/fio.dat"; rmdir "$dir" 2>/dev/null
done
python3 "$HERE/summarize.py" "$OUT" | tee "$OUT/summary.md"
say "done: $OUT"
