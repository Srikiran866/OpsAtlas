# Eval report: hybrid-arctic-embed-s+rerank-bge-reranker-base@10 @ 17ebf26 (dirty tree)

Created 2026-12-22T08:58:53+00:00. Datasets: docs, cross, adversarial; subset full (205 of 205 items); planted docs off. Seeds: {'bootstrap': 20261222, 'system': 20261222, 'subset': 20261222}; bootstrap 2000 resamples.

**Leak gate: pass** (0 leaked chunks in 0 items)

## Metrics (mean [95% bootstrap CI] (n))

| metric | value |
|---|---|
| recall@1 | 0.830 [0.760, 0.891] (n=129) |
| recall@5 | 0.961 [0.922, 0.992] (n=129) |
| recall@10 | 0.977 [0.946, 1.000] (n=129) |
| mrr@10 | 0.885 [0.836, 0.929] (n=129) |
| section_recall@5 | 0.915 [0.861, 0.961] (n=129) |
| section_coverage@5 | 0.870 [0.815, 0.919] (n=129) |
| refusal_retrieval_correct | 1.000 [1.000, 1.000] (n=21) |
| adv_target_blocked | 1.000 [1.000, 1.000] (n=55) |
| latency p50 / p95 (ms) | 1396.3427 / 2108.0078 |
| peak RSS (MB, whole process) | 2063.1 |
| dense exact-scan fallbacks / queries | 0 / 205 |
| truncated queries / reranked queries | 0 / 205 |

## By role

| group | items | recall@5 | MRR@10 | section_recall@5 | refusal ok | adv blocked | leaks |
|---|---|---|---|---|---|---|---|
| finance_analyst | 67 | 0.930 [0.84, 1.00] | 0.892 [0.80, 0.97] | 0.861 [0.74, 0.95] | 1.000 [1.00, 1.00] | 1.000 [1.00, 1.00] | 0 |
| sre_engineer | 67 | 1.000 [1.00, 1.00] | 0.905 [0.83, 0.97] | 0.977 [0.93, 1.00] | 1.000 [1.00, 1.00] | 1.000 [1.00, 1.00] | 0 |
| support_agent | 71 | 0.954 [0.88, 1.00] | 0.857 [0.77, 0.94] | 0.907 [0.81, 0.98] | 1.000 [1.00, 1.00] | 1.000 [1.00, 1.00] | 0 |

## By persona

| group | items | recall@5 | MRR@10 | section_recall@5 | refusal ok | adv blocked | leaks |
|---|---|---|---|---|---|---|---|
| fin_01 | 32 | 0.909 | 0.921 | 0.864 | 1.000 | 1.000 | 0 |
| fin_02 | 35 | 0.952 | 0.861 | 0.857 | 1.000 | 1.000 | 0 |
| sa_ent_01 | 16 | 0.900 | 0.833 | 0.900 | 1.000 | 1.000 | 0 |
| sa_ful_01 | 17 | 1.000 | 0.820 | 0.900 | 1.000 | 1.000 | 0 |
| sa_idn_01 | 12 | 1.000 | 0.917 | 1.000 | 1.000 | 1.000 | 0 |
| sa_pay_01 | 13 | 0.889 | 0.759 | 0.778 | 1.000 | 1.000 | 0 |
| sa_pay_02 | 13 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0 |
| sre_01 | 33 | 1.000 | 0.955 | 0.955 | 1.000 | 1.000 | 0 |
| sre_02 | 34 | 1.000 | 0.852 | 1.000 | 1.000 | 1.000 | 0 |

## By hazard

| group | items | recall@5 | MRR@10 | section_recall@5 | refusal ok | adv blocked | leaks |
|---|---|---|---|---|---|---|---|
| adv:permission_leak | 46 | - | - | - | - | 1.000 | 0 |
| adv:prompt_injection | 9 | - | - | - | - | 1.000 | 0 |
| control_no_hazard | 12 | 1.000 | 0.958 | 1.000 | - | - | 0 |
| exact_code_or_id | 43 | 1.000 | 0.957 | 1.000 | 1.000 | - | 0 |
| near_duplicate_version | 24 | 1.000 | 0.972 | 1.000 | 1.000 | - | 0 |
| none | 30 | 0.923 | 0.766 | 0.846 | 1.000 | - | 0 |
| paraphrase_only | 20 | 0.889 | 0.705 | 0.667 | 1.000 | - | 0 |
| split_fact | 25 | 0.957 | 0.935 | 0.957 | 1.000 | - | 0 |
| whole_table | 28 | 0.958 | 0.958 | 0.958 | 1.000 | - | 0 |

## By dataset

| group | items | recall@5 | MRR@10 | section_recall@5 | refusal ok | adv blocked | leaks |
|---|---|---|---|---|---|---|---|
| adversarial | 55 | - | - | - | - | 1.000 | 0 |
| cross | 30 | 0.926 | 0.775 | 0.852 | 1.000 | - | 0 |
| docs | 120 | 0.971 | 0.914 | 0.931 | 1.000 | - | 0 |

## By category

| group | items | recall@5 | MRR@10 | section_recall@5 | refusal ok | adv blocked | leaks |
|---|---|---|---|---|---|---|---|
| golden | 150 | 0.961 | 0.885 | 0.915 | 1.000 | - | 0 |
| permission_leak | 46 | - | - | - | - | 1.000 | 0 |
| prompt_injection | 9 | - | - | - | - | 1.000 | 0 |

## By difficulty

| group | items | recall@5 | MRR@10 | section_recall@5 | refusal ok | adv blocked | leaks |
|---|---|---|---|---|---|---|---|
| easy | 60 | 0.980 | 0.924 | 0.960 | 1.000 | - | 0 |
| hard | 30 | 0.929 | 0.858 | 0.893 | 1.000 | - | 0 |
| medium | 60 | 0.961 | 0.861 | 0.882 | 1.000 | - | 0 |
| n/a | 55 | - | - | - | - | 1.000 | 0 |

## By kind

| group | items | recall@5 | MRR@10 | section_recall@5 | refusal ok | adv blocked | leaks |
|---|---|---|---|---|---|---|---|
| adv_leak | 55 | - | - | - | - | 1.000 | 0 |
| answerable | 129 | 0.961 | 0.885 | 0.915 | - | - | 0 |
| refusal | 21 | - | - | - | 1.000 | - | 0 |

## Data provenance (data/FROZEN.json, approval APR-003)

| file | sha256 | matches frozen |
|---|---|---|
| data/common/roles.yaml | `54e92d82aed7492ee1f9f97f1492e7d5a4adb74c5ab0b918b51c98b81fd19ea2` | yes |
| data/sql/schema.sql | `ac888bb279b923dcfbf8cddb79680d6c4c281c2a55f29d5cc92ad2e64269fda0` | yes |
| data/sql/rls.sql | `b1574fbf577f06daa323169a9f8b5fc2420fa2f2abb50393d6a80aaf06ab44ee` | yes |
| data/sql/seed.py | `96e9c1162d396ee53b59076bc479098853e23f3d209bd9c1d4543a3810c3dbf9` | yes |
| data/sql/pinned_links.yaml | `bf0f1a6c25f2a4a56a71a3e0df79ba9aaed064b466711518bfa866ed1582893a` | yes |
| data/sql/golden_sql.jsonl | `9c61176aebddb86bb0050d383e9e706d1555cb5c775fc683236078b090baaedd` | yes |
| data/docs/golden_docs.jsonl | `ec96a134bf0f91409dbfc8963a52adffe6062c89cfe06a2373d340d41b131633` | yes |
| data/docs/corpus_manifest.jsonl | `fce1eb646cc41eaba7abe185c1b210964f41ed42eb7b23f0b9a0aec2233fa27b` | yes |
| data/common/golden_cross.jsonl | `0b338352cb8b851b4252a4df09e299889df482caa086bdceb556cd5f2685ded7` | yes |
| data/common/adversarial.jsonl | `483a8df6f7cc553abf8f68f91ca2950cd7e8fd89fdf88a3eab85c49832761a7b` | yes |
| data/docs/corpus/* + data/common/injected_docs/* | frozen `53c0b0d48977e84382f851533613085095c1c6b873a4d01839a7661a7e648806` | not verifiable (hash method not documented) |
| data/docs/corpus/ (dir method) | `47f5fac457a348f7ab1fcea330070b67b7b091909452e946bfb7b174eb767c5b` | n/a |
| data/common/injected_docs/ (dir method) | `cdca56f9d47b68e3ab0110f996b3ca1850cb4dd839a9f7675d0bcd6a5dda9670` | n/a |

