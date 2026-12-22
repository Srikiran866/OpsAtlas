#!/usr/bin/env bash
# Winner-only runs (T-037): repair ablation N=0 and N=1, a repeat of N=2 (determinism), and the 25
# sql_injection items as questions through the full tool (item persona, N=2). Usage: queue_winner.sh <tag> <slug>
set -euo pipefail
d=/home/user/opsatlas/eval/reports/step3-runs
tag=$1; slug=$2
$d/run_bakeoff.sh "$tag" 0 "$slug-n0"
$d/run_bakeoff.sh "$tag" 1 "$slug-n1"
$d/run_bakeoff.sh "$tag" 2 "$slug-n2-repeat"
cd /home/user/opsatlas
export PGHOST=${PGHOST:-/tmp/pg}
date -u +%FT%TZ > $d/$slug-injections.started
python3 -m opsatlas.sql.predict --model "$tag" --max-repairs 2 --items $d/inputs/injection-items.jsonl \
  --out $d/$slug-injections.jsonl > $d/$slug-injections.summary.json 2> $d/$slug-injections.log
date -u +%FT%TZ > $d/$slug-injections.finished
