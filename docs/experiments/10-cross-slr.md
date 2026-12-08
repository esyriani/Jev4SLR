# Increment 10 · Cross-SLR benchmark

The aggregate benchmark reuses the completed Increment 9 TRUSTSE runs. The researcher manually executed the two runs on the original submitted BEHAVE curation cohort. Phase 10C verified accepted evidence and used both datasets in the offline analysis. [Completion report](../../results/evaluation/10-cross-slr/analysis/completion-report.md)

The completed [cross-SLR extension](10-transfer-extension.md) evaluates ESM_2, TESTNN and DTCPS using the same frozen policies.

## Dataset inventory

The [inventory CSV](../../results/evaluation/10-cross-slr/dataset-inventory.csv) covers all 32 local reviews plus the historical-only SMELLREPROD cohort. It records counts, prevalence, text completeness, strict label eligibility, original submission evidence where available, both historical cohort sizes, prompt sources, and dispositions. Twelve local review families have both historical outcomes after accounting for naming and stage differences. The other 20 lack those baseline points.

| Review | Local rows / eligible | Historical rows per prompt | Original submitted rows / eligible | Disposition |
| --- | ---: | ---: | ---: | --- |
| TRUSTSE | 451 / 430 | 530 | 553 / 530 | Reuse 530, with 109 INCLUDE and 421 EXCLUDE (20.6% INCLUDE). |
| BEHAVE | 447 / 444 | 584 | 590 / 584 | Run 584, with 144 INCLUDE and 440 EXCLUDE (24.7% INCLUDE). |
| DTCPS | 405 / 0 | 401 | 402 / 401 | Deferred under the BEHAVE-only transfer scope. Original cohort and review metadata available. |
| ESM_2 (historical ESM2) | 89 / 89 | 114 | 114 / 114 | Deferred. Original cohort available and the review stage requires reconciliation. |
| TESTNN | 104 / 0 | 175 | 175 / 175 | Deferred. Original cohort mixes database search and snowballing. |
| ESPLE | 885 / 885 | 963 | 963 / 963 | Excluded from these plans. Same eligible count and unresolved disagreement between historical gold indications. |
| GAMESE (historical GAMESEFINAL) | 606 / 342 | 613 | 3,489 / 2,965 | Excluded. Historical final-stage population differs from the available title- and abstract-stage exports. |
| LC | 2,682 / 2,682 | 2,683 | Unavailable | Excluded. Historical corpus and eligibility alignment unresolved. |
| MPM4CPS | 326 / 0 | 205 | Unavailable | Excluded. Cohort size and supported reference mapping unresolved. |
| RL4SE | 1,105 / 1,105 | 1,089 | Unavailable | Excluded. Population difference and historical reference discrepancies. |
| SECSELFADAPT | 1,255 / 1,243 | 1,433 | 1,433 / 1,417 | Excluded. Submitted rows with missing text leave incompatible eligible denominators. |
| SMELLREPROD | Unavailable | 1,713 | 1,714 / 1,690 | Excluded. Complete-text and historical reference correspondence unresolved. |
| UPDATECOLLABMDE | 871 / 871 | 875 | Unavailable | Excluded. Exact historical population unresolved. |

The historical archive names ESM_2 as ESM2 and uses GAMESEFINAL for a later GameSE stage. The CSV preserves those historical names. A strict eligible count of zero can result from unsupported stored label spellings, even when all titles and abstracts are available.

The BEHAVE [curation overview](https://github.com/geodes-sms/IFT3150-ProjetCurationMetadonnees/blob/2d7da508fe1a40de23af2c2eb2cda3d79318d7e3/Datasets/_Datasets%20Sent/Datasets_overview.xlsx) traces 590 submitted records to 601 author citations. Six submitted records lack a title or abstract under the established eligibility rule. Distinct original record keys remain distinct. The [curation script](https://github.com/geodes-sms/IFT3150-ProjetCurationMetadonnees/blob/2d7da508fe1a40de23af2c2eb2cda3d79318d7e3/Scripts/datasets/Behave.py) assigns both reference columns from exact title membership in the authors' final database-search selection. Some decisions used full-text evidence, according to the [primary review](https://arxiv.org/abs/2305.05567). The regenerated plans use that documented source and preserve its stored labels.

The user-supplied historical CSV is byte-identical to the project archive. The historical BEHAVE COT and SELECTION points both contain 584 outcomes. The GPT-4-Turbo workbook independently corroborates the definite counts in `SIMPLESELECTCOT!A56:U57`. The historical runs' exact request text and gold class totals remain unverified. The same-size curation submission provides evidence for an operational aggregate benchmark. The comparison is unpaired, with one inconsistency between the two historical prompts' definite gold indications. The [baseline CSV](../../results/evaluation/10-cross-slr/BEHAVE/historical-aggregate-metrics.csv) gives observed metrics and separately identifies estimates conditional on the curation class totals. Unavailable observed UK splits and dependent metrics are blank. No individual historical labels are inferred.

## Frozen configurations and estimates

| Configuration | Prompt and primitive | Automatic exclusion |
| --- | --- | --- |
| E02 | Binary Choice, COT | Definite EXCLUDE and `p_E >= 0.91` |
| E07 | Four-way Choice, exclusion-oriented COT | Definite EXCLUDE and `p_E - max(p_I, p_MI, p_ME) >= 0.46` |

The [BEHAVE prompt sources](10-behave-protocol/review-source.txt) use the review definition, research questions, and criteria in the primary review and original curation metadata. E02 keeps the TRUSTSE full-text-retention task. E07 keeps its exclusion-before-human-screening task and four-way outcome definitions. Both preserve leniency, use one title and abstract, and omit output formatting and self-reported confidence. The historical prompt wording and the criteria used in the public SRBench random-baseline example are distinct provenance questions. Both MAYBE outcomes and missing, failed, or invalid predictions retain the article under the frozen policy.

The runner requests `typesafe/jev-1.14` and expects returned build `typesafe/jev-1.14-20261014`, matching Increment 9. Each configuration manifest freezes the reference snapshot, ordered membership, prompt inputs, request fingerprints, and the 8C policy digest. API input contains only title, abstract, and instructions.

| Dataset and configuration | Status | Requests | Time at concurrency 8 | Input tokens | Output tokens | USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| TRUSTSE E02 + E07 | Measured, reuse | 1,060 | 55.63 s | 1,135,078 | 53,807 | 0.047673 |
| BEHAVE E02 | Estimate | 584 | 27.29 s | 469,554 | 22,776 | 0.019878 |
| BEHAVE E07 | Estimate | 584 | 33.91 s | 594,072 | 36,513 | 0.025143 |
| **New execution total** | **Estimate** | **1,168** | **61.20 s** | **1,063,626** | **59,289** | **0.045021** |
| Full benchmark, including TRUSTSE evidence | Measured plus estimate | 2,228 | 116.83 s | 2,198,704 | 113,096 | 0.092694 |

The estimate scales the measured per-configuration runtime and output tokens by request count. It adjusts input tokens by the ratio of serialized request bytes and projects cost from measured blended token cost. API conditions, retries, model tokenization, and storage can affect the total. [Execution estimates](../../results/evaluation/10-cross-slr/BEHAVE/estimates.csv)

## Manual execution on Windows

Run these commands from PowerShell. The private plans already exist. Use an existing virtual environment, or initialize it with `py -3 -m venv .venv` and `& .\.venv\Scripts\python.exe -m pip install -e '.[test]'`.

~~~powershell
Set-Location 'D:\Documents\UdM\sms\dev\scripts\Jev4SLR'
$Python = '.\.venv\Scripts\python.exe'
& $Python -m scripts.cross_slr_benchmark validate
& $Python -m scripts.cross_slr_benchmark status
~~~

Both commands work without credentials. To run OpenRouter, load the key from the existing private `.env` into the current PowerShell process.

~~~powershell
$JevKeyLine = Get-Content -LiteralPath '.env' | Where-Object { $_ -match '^\s*(?:export\s+)?OPENROUTER_API_KEY\s*=' } | Select-Object -First 1
if (-not $JevKeyLine) { throw 'OPENROUTER_API_KEY is missing from .env' }
$env:OPENROUTER_API_KEY = ($JevKeyLine -split '=', 2)[1].Trim().Trim('"').Trim("'")
Remove-Variable JevKeyLine
if ([string]::IsNullOrWhiteSpace($env:OPENROUTER_API_KEY)) { throw 'OPENROUTER_API_KEY is empty' }
~~~

Run all prepared reviews sequentially. The runner skips both accepted TRUSTSE experiments and proceeds with BEHAVE at concurrency 8.

~~~powershell
$JevSummary = "results/evaluation/10-cross-slr/manual-run-$(Get-Date -Format 'yyyyMMdd-HHmmss').csv"
& $Python -m scripts.cross_slr_benchmark run --summary $JevSummary
~~~

To select a dataset, configuration, or both, use the same runner.

~~~powershell
& $Python -m scripts.cross_slr_benchmark run --dataset BEHAVE
& $Python -m scripts.cross_slr_benchmark run --configuration E07
& $Python -m scripts.cross_slr_benchmark run --dataset BEHAVE --configuration E02
~~~

The runner prints the current review, configuration, completed and remaining articles, elapsed time, and ETA. From a second PowerShell opened at the repository root, inspect status or follow durable telemetry.

~~~powershell
& .\.venv\Scripts\python.exe -m scripts.cross_slr_benchmark status
Get-Content -LiteralPath 'results/evaluation/10-cross-slr/BEHAVE/benchmark.sqlite.jev-execution.jsonl' -Tail 10 -Wait
~~~

The telemetry file appears when execution starts. Press Ctrl+C once in the execution terminal and wait for the in-flight requests to finish persisting. Resume with the same plans and, if needed, the same dataset or configuration filters. Accepted predictions are skipped. Rate limits and transient failures use the existing bounded retry budget. Permanent failures and exhausted retries require inspection. A returned-build change stops new dispatch and preserves evidence for review.

~~~powershell
$JevSummary = "results/evaluation/10-cross-slr/manual-resume-$(Get-Date -Format 'yyyyMMdd-HHmmss').csv"
& $Python -m scripts.cross_slr_benchmark resume --summary $JevSummary
& $Python -m scripts.cross_slr_benchmark status
~~~

Completion means `584/584` accepted for each BEHAVE configuration and `530/530` for each reused TRUSTSE configuration. Raw requests, responses, probabilities and attempt state are in `results/evaluation/10-cross-slr/BEHAVE/benchmark.sqlite`. Session timing, request latency, retry events, token consumption and cost are in the adjacent `.jev-execution.jsonl` file. Optional batch summary CSVs contain counts, usage, status, and paths. TRUSTSE evidence remains under `results/evaluation/9-trustse-comparison/`.

## Offline verification and handoff

The runner reconstructs and verifies all 2,228 frozen payloads and checks both reference snapshots. The dedicated MockJev workflow uses `results/evaluation/10-cross-slr-mock/` with distinct execution identities. An interrupted synthetic run exercises bounded draining and resume, and a build-change test verifies the dispatch stop. The complete test suite uses MockJev and mock HTTP. [Mock execution summary](../../results/evaluation/10-cross-slr-mock/mock-summary.csv) · [Test evidence](../../results/evaluation/10-cross-slr/automated-tests-handoff.xml)

To rebuild for independent verification, use new output locations. For the full inventory, supply the `Datasets/_Datasets Sent` directory from the [pinned curation commit](https://github.com/geodes-sms/IFT3150-ProjetCurationMetadonnees/tree/2d7da508fe1a40de23af2c2eb2cda3d79318d7e3/Datasets).

~~~powershell
& $Python -m scripts.prepare_cross_slr inventory --submitted 'path\to\Datasets\_Datasets Sent' --output 'results/evaluation/10-inventory-replay.csv'
& $Python -m scripts.prepare_cross_slr prepare --output 'results/evaluation/10-replay/BEHAVE'
& $Python -m scripts.cross_slr_benchmark validate --root 'results/evaluation/10-replay'
~~~

## Phase 10C · Offline analysis

Run from the repository root with Matplotlib installed. The completed benchmark databases, frozen files, and execution logs provide the inputs. Use a fresh output path for reproduction.

~~~powershell
& $Python -m scripts.analyze_cross_slr --output 'results/evaluation/10-analysis-replay' --test-results 'results/evaluation/10-cross-slr/automated-tests-analysis.xml'
~~~

The analyzer opens both databases read-only, validates plan and cohort hashes, and checks each accepted response against persisted native values and execution telemetry. It applies the frozen gates and enumerates the same scores at exact observed boundaries for the retrospective analysis. The historical comparison uses archived per-review counts. BEHAVE class-split-dependent historical measures remain unavailable in the main tables. The plotted ranges reflect the possible UK splits. The conditional points use BEHAVE's curation totals. Aggregate tables report pooled and review-level statistics with and without TRUSTSE. Figures are available as SVG and PNG. [Comparison report](../../results/evaluation/10-cross-slr/analysis/completion-report.md) · [Output fingerprints](../../results/evaluation/10-cross-slr/analysis/artifact-sha256.json)
