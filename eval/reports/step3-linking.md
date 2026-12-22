# Step 3 schema-linking recall (T-037)

Date 2026-12-22. 102 answerable golden_sql items; expected tables = base tables of expected_sql (mean 1.412 per item). Live role catalogs: support_agent 3 tables, sre_engineer 6 tables, finance_analyst 5 tables. arctic-embed-s. Config: top_k=6, keyword_weight=0.5. 95% CI = percentile bootstrap over items (10,000 resamples).

Reproduce: `PGHOST=/tmp/pg python3 -m eval.step3_linking`.

## Product setting: all expected tables in the top k (primary) and mean table recall

| k | all found | table recall | support | sre | finance |
|---|---|---|---|---|---|
| 1 | 0.578 [0.480, 0.676] | 0.729 [0.658, 0.792] | 0.882 | 0.529 | 0.324 |
| 2 | 0.755 [0.667, 0.833] | 0.868 [0.819, 0.913] | 1.000 | 0.676 | 0.588 |
| 3 | 0.843 [0.774, 0.912] | 0.917 [0.873, 0.951] | 1.000 | 0.824 | 0.706 |
| 4 | 0.902 [0.833, 0.961] | 0.951 [0.918, 0.977] | 1.000 | 0.853 | 0.853 |
| 5 | 0.951 [0.902, 0.990] | 0.979 [0.961, 0.995] | 1.000 | 0.853 | 1.000 |
| 6 | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] | 1.000 | 1.000 | 1.000 |

A k at or above a role's catalog size is trivially 1.0 for that role (support has 3 tables, finance 5, sre 6), so only sre is measured at k=6 and k>=3 measures only sre and finance.

## Weight comparison (all found)

| k | product | dense_only | keyword_w2 |
|---|---|---|---|
| 1 | 0.578 [0.480, 0.676] | 0.539 [0.441, 0.637] | 0.578 [0.480, 0.676] |
| 2 | 0.755 [0.667, 0.833] | 0.716 [0.627, 0.804] | 0.755 [0.667, 0.833] |
| 3 | 0.843 [0.774, 0.912] | 0.824 [0.745, 0.892] | 0.843 [0.765, 0.912] |
| 4 | 0.902 [0.833, 0.961] | 0.873 [0.804, 0.931] | 0.902 [0.843, 0.951] |
| 5 | 0.951 [0.902, 0.990] | 0.951 [0.902, 0.990] | 0.951 [0.902, 0.990] |
| 6 | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] | 1.000 [1.000, 1.000] |

Rank latency (ms, per question, warm): product p50 41.07 / p95 65.77; dense_only p50 50.85 / p95 70.06; keyword_w2 p50 34.77 / p95 54.1 (measured while a bake-off model ran on the same 4 vCPUs, so an upper bound).

## Misses of the product setting

- k=2: 25 items: SQL-042 (sre_engineer) wants services+teams, got services, incidents; SQL-043 (sre_engineer) wants employees+oncall_shifts+teams, got oncall_shifts, services; SQL-049 (sre_engineer) wants deployments+services, got deployments, incidents; SQL-059 (sre_engineer) wants incidents+services, got incidents, deployments; SQL-065 (sre_engineer) wants employees+oncall_shifts, got oncall_shifts, incidents; SQL-068 (sre_engineer) wants employees+oncall_shifts+teams, got oncall_shifts, incidents; SQL-071 (sre_engineer) wants deployments+services, got incidents, deployments; SQL-073 (sre_engineer) wants deployments+incidents+services, got incidents, services; SQL-074 (sre_engineer) wants deployments+services+teams, got teams, deployments; SQL-078 (sre_engineer) wants incidents, got oncall_shifts, deployments; SQL-080 (sre_engineer) wants deployments+employees, got incidents, services; SQL-084 (finance_analyst) wants budgets+teams, got budgets, cost_records ...
- k=3: 16 items: SQL-042 (sre_engineer) wants services+teams, got services, incidents, deployments; SQL-043 (sre_engineer) wants employees+oncall_shifts+teams, got oncall_shifts, services, incidents; SQL-065 (sre_engineer) wants employees+oncall_shifts, got oncall_shifts, incidents, services; SQL-068 (sre_engineer) wants employees+oncall_shifts+teams, got oncall_shifts, incidents, services; SQL-074 (sre_engineer) wants deployments+services+teams, got teams, deployments, oncall_shifts; SQL-080 (sre_engineer) wants deployments+employees, got incidents, services, deployments; SQL-084 (finance_analyst) wants budgets+teams, got budgets, cost_records, services; SQL-086 (finance_analyst) wants cost_records, got vendor_contracts, budgets, teams; SQL-089 (finance_analyst) wants budgets+teams, got budgets, cost_records, vendor_contracts; SQL-091 (finance_analyst) wants cost_records+services, got cost_records, vendor_contracts, budgets; SQL-099 (finance_analyst) wants budgets+cost_records+teams, got budgets, teams, services; SQL-103 (finance_analyst) wants cost_records+services, got cost_records, budgets, vendor_contracts ...
- k=4: 10 items: SQL-042 (sre_engineer) wants services+teams, got services, incidents, deployments, oncall_shifts; SQL-043 (sre_engineer) wants employees+oncall_shifts+teams, got oncall_shifts, services, incidents, teams; SQL-065 (sre_engineer) wants employees+oncall_shifts, got oncall_shifts, incidents, services, teams; SQL-068 (sre_engineer) wants employees+oncall_shifts+teams, got oncall_shifts, incidents, services, deployments; SQL-080 (sre_engineer) wants deployments+employees, got incidents, services, deployments, oncall_shifts; SQL-084 (finance_analyst) wants budgets+teams, got budgets, cost_records, services, vendor_contracts; SQL-089 (finance_analyst) wants budgets+teams, got budgets, cost_records, vendor_contracts, services; SQL-112 (finance_analyst) wants cost_records+teams, got cost_records, budgets, vendor_contracts, services; SQL-115 (finance_analyst) wants cost_records+services, got cost_records, budgets, vendor_contracts, teams; SQL-118 (finance_analyst) wants cost_records+teams, got teams, services, budgets, vendor_contracts
- k=5: 5 items: SQL-042 (sre_engineer) wants services+teams, got services, incidents, deployments, oncall_shifts, employees; SQL-043 (sre_engineer) wants employees+oncall_shifts+teams, got oncall_shifts, services, incidents, teams, deployments; SQL-065 (sre_engineer) wants employees+oncall_shifts, got oncall_shifts, incidents, services, teams, deployments; SQL-068 (sre_engineer) wants employees+oncall_shifts+teams, got oncall_shifts, incidents, services, deployments, teams; SQL-080 (sre_engineer) wants deployments+employees, got incidents, services, deployments, oncall_shifts, teams

## Reading

- The product top_k=6 includes every table of every catalog, so linking can never drop a needed table today; recall is 1.0 by construction, and the prompt carries the whole role schema.
- A smaller k would shorten the prompt (mean ~2.1k prompt tokens with the whole schema; on the CPU VM prompt processing plus load is 12-38% of LLM wall time (qwen3.5:4b 38%), generation the rest, see step3-model-bakeoff.md) at the cost of the misses listed above. Choosing k is a G2 decision (T-038); this table is its evidence.
- Numbers reproduce the developer's T-031 smoke exactly (all-found 0.578/0.755/0.843/0.902/0.951/1.000 at k=1..6).
