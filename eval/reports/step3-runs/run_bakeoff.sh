#!/usr/bin/env bash
# Step 3 bake-off driver (T-037): one model at a time, others unloaded via keep_alive 0, file order.
# usage: run_bakeoff.sh <tag> <max_repairs> <label>
set -euo pipefail
cd /home/user/opsatlas
export PGHOST=${PGHOST:-/tmp/pg}
tag=$1; n=$2; label=$3
for m in qwen3.5:4b qwen2.5-coder:3b phi4-mini:3.8b; do
  curl -s 127.0.0.1:11434/api/generate -d "{\"model\":\"$m\",\"keep_alive\":0}" >/dev/null || true
done
sleep 2
out=eval/reports/step3-runs/$label
date -u +%FT%TZ > $out.started
python3 -m opsatlas.sql.predict --model "$tag" --max-repairs "$n" --out $out.jsonl > $out.summary.json 2> $out.log
date -u +%FT%TZ > $out.finished
