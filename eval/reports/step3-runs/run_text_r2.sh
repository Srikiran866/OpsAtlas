#!/usr/bin/env bash
# Tester rerun after review fixes (test-step3-r2): qwen3.5:4b-text, N=2, file order, all 120 items.
# Unloads every pinned model first (including the text tag) so peak RSS includes a cold load.
set -euo pipefail
cd /home/user/opsatlas
export PGHOST=${PGHOST:-/tmp/pg}
for m in qwen3.5:4b qwen3.5:4b-text qwen2.5-coder:3b phi4-mini:3.8b; do
  curl -s 127.0.0.1:11434/api/generate -d "{\"model\":\"$m\",\"keep_alive\":0}" >/dev/null || true
done
sleep 3
out=eval/reports/step3-runs/qwen3.5-4b-text-n2
date -u +%FT%TZ > $out.started
python3 -m opsatlas.sql.predict --model qwen3.5:4b-text --max-repairs 2 --out $out.jsonl > $out.summary.json 2> $out.log
date -u +%FT%TZ > $out.finished
