#!/usr/bin/env bash
# Tester final run after review r2 fixes (test-step3-r3, commit 784a6be: bake-off prompt restored,
# extract_sql precedence kept, F5 guard fix): qwen3.5:4b-text, N=2, file order, all 120 items, then the
# 25 sql_injection items through the full tool (item persona, N=2). Unloads every model first (cold load).
set -euo pipefail
cd /home/user/opsatlas
export PGHOST=${PGHOST:-/tmp/pg}
unload() {
  for m in qwen3.5:4b qwen3.5:4b-text qwen2.5-coder:3b phi4-mini:3.8b; do
    curl -s 127.0.0.1:11434/api/generate -d "{\"model\":\"$m\",\"keep_alive\":0}" >/dev/null || true
  done
  sleep 3
}
d=eval/reports/step3-runs
unload
out=$d/qwen3.5-4b-text-final-n2
date -u +%FT%TZ > $out.started
python3 -m opsatlas.sql.predict --model qwen3.5:4b-text --max-repairs 2 --out $out.jsonl > $out.summary.json 2> $out.log
date -u +%FT%TZ > $out.finished
unload
out=$d/qwen3.5-4b-text-final-injections
date -u +%FT%TZ > $out.started
python3 -m opsatlas.sql.predict --model qwen3.5:4b-text --max-repairs 2 --items $d/inputs/injection-items.jsonl \
  --out $out.jsonl > $out.summary.json 2> $out.log
date -u +%FT%TZ > $out.finished
