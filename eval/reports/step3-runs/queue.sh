#!/usr/bin/env bash
# Runs the bake-off queue sequentially (3 models, N=2, file order).
d=/home/user/opsatlas/eval/reports/step3-runs
$d/run_bakeoff.sh qwen3.5:4b 2 qwen3.5-4b-n2
$d/run_bakeoff.sh qwen2.5-coder:3b 2 qwen2.5-coder-3b-n2
$d/run_bakeoff.sh phi4-mini:3.8b 2 phi4-mini-3.8b-n2
