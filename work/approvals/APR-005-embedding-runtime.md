---
id: APR-005
gate: G4
status: pending
requested_by: manager
blocks: [T-017, T-020]
---
## Decision needed
Which runtime to install for local embedding and reranker models (T-017, T-020).

## Options
1. fastembed + onnxruntime (ONNX models on CPU). Wheels: onnxruntime 27.8 MB, fastembed 0.2 MB; no PyTorch. Supports bge-small, e5-small, MiniLM embedders and MiniLM / bge cross-encoder rerankers.
2. sentence-transformers + PyTorch CPU. Widest model choice; PyTorch CPU is roughly 200 MB download and about 1 GB installed, plus higher RAM at runtime.

## Recommendation
Option 1. The laptop budget is ~5 GB RAM for the whole stack; ONNX keeps the footprint small and is usually faster on CPU. If a candidate model is missing from fastembed, the bake-off records that and we revisit.

## Evidence
Measured wheel sizes from pip download on 2026-12-22 (onnxruntime-1.32.0 cp313 manylinux: 27,780,404 bytes; fastembed-0.10.0: 185,464 bytes). torch is not installed in the environment today.

## Human response
