---
id: T-017
title: "Embedding model bake-off"
owner: developer
step: 2
status: todo
depends_on: [T-014, T-016]
needs_approval: null
review_round: 0
---
## Goal
Choose the embedding model from measured numbers (APR-004, runtime fastembed/ONNX per APR-005).

## Acceptance criteria (each must be checkable)
- [ ] src/opsatlas/embed/ Embedder interface + fastembed implementation for 3 candidates (bge-small-en-v1.5, all-MiniLM-L6-v2, and a third fastembed-supported small English model; e5-small-v2 is unavailable in fastembed), pinned names; on-disk cache
- [ ] Embeddings loaded into docs.chunks; embedding dim config set from the chosen model
- [ ] Dense-only retriever usable by eval/run.py for each candidate
- [ ] tester: eval/reports/step2-embed-bakeoff.md with recall@5, MRR (CIs), corpus embed time, query p95, peak RAM, model size; winner by rule (highest recall@5; within CI -> faster/smaller wins; exclude >1.5 GB RAM)
- [ ] ADR for the model choice; FAQ-014 512-token table truncation impact reported
- [ ] thresholds.yaml store.* evidence pointers set (T-016 review F1); rls.sql notes EXPLAIN ANALYZE and catalog-count gaps (F2)

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
