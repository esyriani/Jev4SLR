# Jev Screening Experiments

A Python CLI for title and abstract screening with TypeSafe Jev. It supports Noul and Choice via OpenRouter or an in-process MockJev. Human reference decisions stay local.

## Install

From the repository root in PowerShell, use Python 3.10 or later.

~~~powershell
py -3 -m venv .venv
$python = '.\.venv\Scripts\python.exe'
& $python -m pip install -e '.[test]'
& $python -m jev_screening --help
~~~

The project uses HTTPX and the Python standard library. The test extra installs pytest. The scripts reuse package code, so run them with the same interpreter.

## Prepare articles and samples

SQLite tools use a PromptSR research snapshot with Dataset and Articles tables. Experiment commands default to data/results.sqlite and accept --database for another snapshot. A snapshot with no Jev tables is initialized from [schema.sql](src/jev_screening/schema.sql).

The reference exporter writes articles.csv with article_id,title,abstract and references.csv with article_id,reference_decision, preserving the source keys and mapping human screening decisions to INCLUDE or EXCLUDE. Validate the files and UTF-8 protocol before screening.

~~~powershell
& $python scripts/export_reference_dataset.py --database data/results.sqlite --dataset TRUSTSE --output data/trustse-new
& $python -m jev_screening validate-dataset --articles data/trustse/articles.csv --references data/trustse/references.csv --protocol data/trustse_COT_jev.txt
~~~

The sampler assigns each slot to the least-filled stratum with spare capacity and uses the seed to break ties. It sorts candidate IDs, draws without replacement, and shuffles the result. Its JSON sidecar records the input fingerprint, seed, counts, and selection settings. Pass a new output path each time.

| --stratify-by | Input | Strata |
| --- | --- | --- |
| confusion (default) | CSV with Prompt,Dataset,Article,Decision and a --prompt filter | TP, TN, FP, FN, UK |
| screening | SQLite, using ScreenedDecision | INCLUDE, EXCLUDE |
| final | SQLite, using FinalDecision | INCLUDE, EXCLUDE |

Confusion mode preserves the source columns and rejects conflicting labels for one ID. UK identifies a historical prediction below its confidence threshold. Ground-truth modes export article_id,reference_decision, count skipped blank decisions, and reject unsupported labels. Use --require-complete-text to restrict the draw to rows with a title and abstract. Use --sample-id to save the ordered ground-truth sample in SQLite.

~~~powershell
$sample = 'trustse-screening-30-seed42'
& $python -m jev_screening sample-status --sample $sample
~~~

To prepare the sample on a fresh snapshot, run these once with a new output path.

~~~powershell
& $python scripts/sample_articles.py --input data/results.sqlite --dataset TRUSTSE --stratify-by screening --size 30 --seed 42 --require-complete-text --sample-id $sample --output data/samples/trustse-screening-30-seed42.csv
& $python -m jev_screening register-prompt --dataset TRUSTSE --prompt COT --original data/trustse_COT.txt --protocol data/trustse_COT_jev.txt
~~~

The prepared TRUSTSE sample has 15 INCLUDE and 15 EXCLUDE references. E01, E02, and E03 use this same sample. The current snapshot has 451 labeled articles. Missing abstracts exclude 21, leaving 430 eligible. The historical 530 IDs per prompt have no verified mapping to this snapshot. See the [TRUSTSE population audit](docs/design-decisions.md#sampling-and-resumption).

## Screen one article

Provide --title and --abstract inline, or select an --article-id from --articles. Dry runs print the request payload offline. Execution writes request.json, response.json, and result.csv to a new --output directory.

~~~powershell
& $python -m jev_screening screen --article-id SYN-001 --title 'Trust factors in software package ecosystems' --abstract 'We study how software engineers assess package maintainers and evaluate trust across software ecosystems.' --protocol data/trustse_COT_jev.txt --primitive noul --dry-run
& $python -m jev_screening screen --article-id SYN-002 --title 'Glazing in nineteenth-century pottery' --abstract 'We compare decorative motifs in museum pottery collections.' --protocol data/trustse_COT_jev.txt --primitive choice --mock --output results/mock-pottery
~~~

MockJev uses the same Decisions schema and returns deterministic synthetic responses with zero token usage and cost. Mock Choice defaults to INCLUDE, EXCLUDE, MAYBE_INCLUDE, and MAYBE_EXCLUDE. Use `--choice-options 2` to request binary Choice. The native choice, distribution, and confidence are saved with the execution record. [Decisions API reference](https://openrouter.ai/docs/api/api-reference/alphadecisions/submit-a-decisions-request)

## Run, resume, and export experiments

Use an explicit sample and a registered prompt. --dry-run validates requests and saves the plan. A run's sample, prompt, payloads, model, backend, and settings are bound by a fingerprint. The defaults are typesafe/jev-1.14, threshold 0.5, HTTP timeout 30 seconds, and three total attempts per article.

~~~powershell
& $python -m jev_screening run --name M01 --dataset TRUSTSE --prompt COT --sample $sample --primitive noul --mock
& $python -m jev_screening run --name M02 --dataset TRUSTSE --prompt COT --sample $sample --primitive choice --mock
& $python -m jev_screening status --name M01
& $python -m jev_screening export --name M01 --name M02 --output results/trustse-cot-mock.csv
~~~

For authorized live smoke tests, set the key with $env:OPENROUTER_API_KEY = Read-Host 'OpenRouter API key' -MaskInput and use screen with a new output path and the desired primitive. For the registered live pair, run the commands below after authorization. The same resume commands recover interrupted runs.

~~~powershell
& $python -m jev_screening resume --name E01
& $python -m jev_screening resume --name E02
& $python -m jev_screening export --name E01 --name E02 --output results/trustse-cot-paired.csv
~~~

`run` and `resume` accept `--concurrency` as a positive integer and default to 1. The coordinator commits attempts for available slots before dispatch, then persists completed responses that are already available. Workers share one HTTPX connection pool for the session. The export follows sample order.

~~~powershell
& $python -m jev_screening run --name M04 --dataset TRUSTSE --prompt COT --sample $sample --primitive choice --mock --concurrency 4
& $python -m jev_screening resume --name M04 --concurrency 2
~~~

Resume keeps accepted successes and respects each article's retry budget. Rate-limit retries wait for the greater of exponential backoff and any valid `Retry-After`. During Ctrl+C or a terminal authentication, permission, or payment error, the runner stops admitting requests and saves results from dispatched workers. A request whose response was never saved may have been billed before a later retry. Give an intentional repeat a new experiment name.

Each execution session appends measurements to `<database filename>.jev-execution.jsonl` beside the database. The log records the configured concurrency, article order, timing, observed in-flight peak, failures, usage, and attempt provenance. Changing concurrency on resume creates a separate session record and leaves the inference fingerprint intact. [Architecture and timing definitions](docs/design-decisions.md#bounded-concurrent-execution).

The prediction export includes the backend, selected attempt, attempt count, status, and local human screening label. For four-way Choice the execution CSV leaves the binary decision field blank and records the native choice and all four probabilities. Obtain screening decisions from the evaluator. Export MockJev and OpenRouter experiments separately. Raw request and response evidence stays in SQLite for experiments and in JSON for single-article runs. Keep data, credentials, and results out of Git.

For a BibTeX comparison, use a distinct experiment name and add `--include-bibtex` to `run`, `resume`, and `export`. The runner adds available entries as a separate state field and skips missing placeholders. The request fingerprint binds this setting and the exact payload. Inspect the source entries for screening annotations before a live run.

### Reproduce the E03 plan

Validate E03 against the existing sample and COT prompt. Compare the saved prompt hash, sample membership, and model with E01 and E02 before an authorized live run. Resume sends requests only for articles eligible under the saved attempt budget.

~~~powershell
& $python -m jev_screening run --name E03 --dataset TRUSTSE --prompt COT --sample $sample --model typesafe/jev-1.14 --primitive choice --choice-options 4 --dry-run
& $python -m jev_screening resume --name E03
~~~

### Reproduce the E04 and E05 plans

Generate the two variants from the registered E02 and E03-MAYBE prompts. Use a fresh output location to inspect another copy of the exact prompts and diffs when the files already exist.

~~~powershell
& $python scripts/prepare_trustse_relevance_prompts.py
& $python -m jev_screening register-prompt --dataset TRUSTSE --prompt COT-REL --original data/trustse_COT_jev.txt --protocol data/trustse_COT_jev_rel.txt
& $python -m jev_screening register-prompt --dataset TRUSTSE --prompt COT-4WAY-REL --original data/trustse_COT_jev_four_way.txt --protocol data/trustse_COT_jev_four_way_rel.txt
& $python -m jev_screening run --name E04 --dataset TRUSTSE --sample $sample --prompt COT-REL --model typesafe/jev-1.14 --primitive choice --choice-options 2 --dry-run
& $python -m jev_screening run --name E05 --dataset TRUSTSE --sample $sample --prompt COT-4WAY-REL --model typesafe/jev-1.14 --primitive choice --choice-options 4 --dry-run
~~~

After authorization, use `resume --name E04` and `resume --name E05` for the live runs. Compare each variant with its own parent. Use a new directory for every report.

~~~powershell
& $python -m jev_screening compare --prompt-comparison --experiments E03-MAYBE E05 --output results/evaluation/e05-native --include-text
foreach ($tau in '0.0', '0.2', '0.4', '0.6', '0.8', '0.9') {
    & $python -m jev_screening compare --prompt-comparison --experiments E02 E04 --confidence-threshold $tau --output "results/evaluation/e04-tau-$tau"
    & $python -m jev_screening compare --prompt-comparison --experiments E03-MAYBE E05 --confidence-threshold $tau --output "results/evaluation/e05-tau-$tau"
}
~~~

## Evaluate stored predictions

New samples freeze their references and article fingerprints at registration. Experiments created on a historical sample freeze a separate reference binding. Use `reproduce` for the original references and `reevaluate` for a separate analysis against a different snapshot. The legacy `evaluate` command flags current labels as unverified when original evidence is unavailable. [Reference workflow and compatibility](docs/experiments/6c-prep.md#reference-commands)

Evaluation is offline and reads accepted predictions from SQLite. Omitting `--confidence-threshold` uses the native category for four-way Choice and a zero cutoff for binary settings.

~~~powershell
& $python -m jev_screening evaluate --experiment E03 --output results/evaluation/e03-native
& $python -m jev_screening compare --experiments E01 E03 --output results/evaluation/e01-e03-native --include-text
& $python -m jev_screening compare --experiments E02 E03 --output results/evaluation/e02-e03-native --include-text
foreach ($tau in '0.0', '0.2', '0.4', '0.6', '0.8', '0.9') {
    & $python -m jev_screening evaluate --experiment E01 --experiment E02 --experiment E03 --confidence-threshold $tau --output "results/evaluation/e03-tau-$tau"
    & $python -m jev_screening compare --experiments E01 E03 --confidence-threshold $tau --output "results/evaluation/e01-e03-tau-$tau"
    & $python -m jev_screening compare --experiments E02 E03 --confidence-threshold $tau --output "results/evaluation/e02-e03-tau-$tau"
}
~~~

For Noul and binary Choice, evaluation uses `P(INCLUDE) >= 0.5` and confidence `abs(2 * P(INCLUDE) - 1)`. Four-way Choice uses the native category and confidence `(p_max - 0.25) / 0.75`. Both MAYBE categories yield UK for further assessment. When a cutoff is supplied, a definite decision below it also becomes UK. Each UK row records the reason. Threshold zero reproduces native categorical screening.

Reports require complete predictions and human labels by default. Use `--allow-partial` for diagnostics. Standard paired comparisons check article IDs, backend, prompt, model, and reference snapshot. Explicit `--prompt-comparison` requires complete evidence, the same returned model build, and exactly matching saved requests apart from their registered instructions. The report exports `prompt-diff.txt`. The common outcomes are INCLUDE, EXCLUDE, and UK. Binary agreement is undefined when a four-way report is paired.

An output directory contains `summary.csv`, `articles.csv`, `native-categories.csv`, and `confidence.csv`. Pairwise reports add `paired.csv`, `transitions.csv` stratified by human reference, and `baseline-errors.csv` for false positives and negatives from the first experiment. Use `--include-text` to include titles and abstracts in article-level and baseline error exports. Undefined metrics are blank in CSV.

Recall measures classification among articles with a definite decision. Retention recall also counts human INCLUDE articles marked UK as retained. The 50% human INCLUDE prevalence is a property of the diagnostic sample. Treat the cutoff sweep as exploratory. See the [metric definitions and limitations](docs/design-decisions.md#offline-effectiveness-evaluation).

## Reproduce the D2 validation

D1 is the development draw with seed 42. D2 is the disjoint draw with seed 43. Freeze the four parent configurations and select the operating points from D1 before the validation requests. The sampler reuses the complete-text filter and the same reference column while withholding D1 IDs.

~~~powershell
$validation = 'results/evaluation/trustse-cot-openrouter-5c'
& $python -m scripts.validate_trustse freeze --output $validation
& $python scripts/sample_articles.py --input data/results.sqlite --dataset TRUSTSE --stratify-by screening --size 30 --seed 43 --require-complete-text --exclude-sample trustse-screening-30-seed42 --sample-id trustse-screening-30-seed43 --output data/samples/trustse-screening-30-seed43.csv
& $python -m scripts.validate_trustse plan --output $validation
~~~

With authorization and the OpenRouter key set in the environment, resume the four saved D2 plans sequentially. The report step is offline and uses the same saved cutoffs. Pass a fresh directory containing the frozen manifests and preflight to reproduce report files without overwriting prior exports. Copy `execution.jsonl` there to include the recorded wall times.

~~~powershell
foreach ($name in 'E02-D2', 'E04-D2', 'E03-MAYBE-D2', 'E05-D2') {
    & $python -m jev_screening resume --name $name
    if ($LASTEXITCODE -ne 0) { break }
}
& $python -m scripts.validate_trustse report --output $validation
~~~

The report includes separate D1 and D2 results, frozen-point comparisons, paired D2 transitions and diagnostics, qualitative review rows, and a secondary pooled analysis when builds match. Negative exclusion rate divides TN by all human EXCLUDE references, including UK. Workload reduction is one minus workload. D2 provides preliminary validation only while its outcomes are held out from prompt, policy, and threshold development.

## Reproduce the exclusion-oriented TRUSTSE experiments

Increment 6A tests one prompt intervention aligned with the manuscript's prefiltering methodology. E06 and E07 ask whether the title and abstract justify exclusion before human screening. Each keeps its parent's primitive, category identifiers and order, eligibility criteria, and intermediate assessment steps. One article and one final Choice question are sent per request. Both MAYBE outcomes enter UK.

The offline plan verifies the saved D1 and D2 samples and complete parent runs, then fingerprints the registered variants and all 120 dry-run requests. For a new authorized run, use a fresh output path and resume the four registered plans sequentially with `OPENROUTER_API_KEY` in the environment. `resume` skips accepted successes. The reports and plots are offline.

~~~powershell
$prefilter = 'results/evaluation/trustse-cot-openrouter-6a'
& $python -m scripts.prefilter_trustse plan --output $prefilter
foreach ($name in 'E06', 'E06-D2', 'E07', 'E07-D2') {
    & $python -m jev_screening resume --name $name
    if ($LASTEXITCODE -ne 0) { break }
}
& $python -m scripts.prefilter_trustse report --output $prefilter
& $python -m pip install matplotlib  # Optional for the two PNG figures
& $python -m scripts.prefilter_trustse plot --output $prefilter
~~~

To reproduce the offline exports from completed runs, copy `configuration-manifest.json` into a fresh directory and use it for `--output` with `report` and `plot`. Copy `execution.jsonl` as well to include recorded wall times. For a single matched comparison, use `compare --experiments E02 E06 --decision-formulation-comparison` with a fresh output directory.

`summary-D1-D2.csv` and `pooled-D1-D2.csv` include the native policy and six prespecified cutoffs. `work-saved-evidence-loss.csv` enumerates exact observed cutoffs, and `matched-evidence-loss-operating-points.csv` compares retrospective outcomes under FN limits. All 60 evaluated articles contribute development evidence for 6A. [Definitions and limitations](docs/design-decisions.md#exclusion-oriented-single-turn-prefiltering).

## COT versus SELECTION

The original TRUSTSE SELECTION prompt supplied by the researcher is archived. The [prompt strategy audit](docs/prompt-strategy-audit.md) records its fingerprint, explicit ANY-exclusion rule, and verified COT comparators. The [comparative evaluation roadmap](docs/roadmap.md) now considers whether to adapt SELECTION during candidate selection in 8B.

The supplied historical COT and SELECTION matrices and their computed metrics are archived separately from the Jev runs. The archive covers the historical 530-article population. [Historical reference and population audit](docs/trustse-provenance-audit.md#historical-aggregate-reference)

Increment 8A checks article and reference alignment, freezes the known development membership, and documents which historical metrics can be used for a future comparison. [Run the offline alignment audit](docs/experiments/8a-alignment.md)

Increment 8B compares the eight Jev configurations on D1, D2, and their pooled development population. The later aggregate comparison uses the approved 530 complete-text curation articles and discloses development overlap. [8B workflow and outputs](docs/experiments/8b-selection.md)

Increment 8C evaluates exact exclusion-score boundaries on the saved E02 and E07 predictions, checks transfer between D1 and D2, and freezes the two policies before benchmark execution. [Offline policy analysis and manifest](docs/experiments/8c-exclusion-policy.md)

Increment 10 compares aggregate TRUSTSE and BEHAVE results using the frozen policies and exact retrospective operating points. [Dataset audit, manual execution, and offline analysis](docs/experiments/10-cross-slr.md)

## Reproduce the D2 stability experiments

Increment 7A uses five new sequential repetitions each of E02-D2 and E03-MAYBE-D2. `plan` verifies the frozen 5C evidence and fingerprints the ten runs against their parents' exact payloads and article order. Each repetition has its own ID and attempt budget. With live authorization and the key set in `OPENROUTER_API_KEY`, `run` resumes unfinished repetitions and skips accepted successes. The original runs serve as a separate historical reference.

~~~powershell
$stability = 'results/evaluation/trustse-cot-openrouter-7a'
& $python -m scripts.repeat_trustse plan --output $stability
& $python -m scripts.repeat_trustse run --output $stability
& $python -m scripts.repeat_trustse report --output $stability
& $python -m scripts.repeat_trustse plot --output $stability  # optional matplotlib
~~~

To reproduce offline exports in a fresh directory, copy `repetition-manifest.json` and `execution.jsonl` there and run `report` and `plot` against the same SQLite snapshot. The manifest carries membership, order, per-request hashes, and historical provenance. `execution.jsonl` records run times and available cache response headers by attempt. The report includes the existing threshold grid and the two frozen D1 cutoffs. [Measures and limitations](docs/design-decisions.md#repeated-inference-measures).

## Concurrency evaluation

The Increment 7B offline integration checks concurrency levels 1, 2, 4, 8, and 16 using synthetic records and controlled MockJev responses. Its scenarios exercise slot refill with a slow request, timeouts, rate limits, partial failures, and interruption. To preserve the synthetic run evidence, choose a fresh output directory.

~~~powershell
$mockCheck = 'results/mock-concurrency-check'
if (Test-Path -LiteralPath $mockCheck) { throw 'Choose a fresh output path.' }
New-Item -ItemType Directory -Path $mockCheck | Out-Null
& $python -m pytest -q tests/test_concurrent_execution.py --basetemp "$mockCheck/fixtures" --junitxml "$mockCheck/integration-tests.xml"
~~~

Increment 7C compares levels 1, 2, 4, 8, and 16 on the same 30 D2 articles in three seeded, randomized blocks. Concurrency 1 on the 7B runner supplies the contemporary baseline. Increment 7A supplies a separate historical reference. The observed short-batch results support using `--concurrency 2` for these two configurations. [Execution study design](docs/design-decisions.md#concurrency-study).

~~~powershell
$scalability = 'results/evaluation/trustse-cot-openrouter-7c'
& $python -m scripts.concurrency_trustse plan --output $scalability --seed 20261207
# Live execution requires explicit authorization and OPENROUTER_API_KEY in the environment.
& $python -m scripts.concurrency_trustse run --output $scalability
& $python -m scripts.concurrency_trustse report --output $scalability
& $python -m scripts.concurrency_trustse plot --output $scalability  # optional matplotlib
~~~

For offline reproduction, copy `concurrency-manifest.json` and `execution-evidence.jsonl` to a fresh directory and use it for `report` and `plot` against the same SQLite snapshot. The reports include run and attempt timings, matched comparisons, independent evaluations, and conditional cost and time projections.

### Execution bottleneck profiling

Increment 7D profiles SQLite commits and the time requests and results spend waiting. The synthetic benchmark uses MockJev with no credentials. Use fresh output directories and run the compared versions on the same storage volume.

Both live configurations met the short-batch recommendation rule at `--concurrency 8` on the study host. The CLI default is 1. [7D results and limitations](results/evaluation/trustse-cot-openrouter-7d/optimization-summary.md)

```powershell
$profile = 'results/evaluation/trustse-cot-openrouter-7d'
& $python -m scripts.profile_execution --output "$profile/offline-optimized" --version '7d-grouped' --levels 16 8 4 2 1
& $python -m scripts.concurrency_trustse plan --increment 7D --output "$profile/live" --seed 20261208
# After an offline improvement and a passing test suite, with explicit live authorization and OPENROUTER_API_KEY
& $python -m scripts.concurrency_trustse run --increment 7D --output "$profile/live"
& $python -m scripts.concurrency_trustse report --increment 7D --output "$profile/live"
& $python -m scripts.execution_optimization_reports --root $profile --live "$profile/live"
```

The archived `baseline-version` contains the instrumented 7C source and the exact optimization inputs. On PowerShell, set `$env:PYTHONPATH` to that directory and run its `profile_execution.py` with the same levels and `--output "$profile/offline-baseline"`. Restore `PYTHONPATH` before running the optimized version. The offline design runs three 30-article repetitions and one 1,000-article repetition per latency distribution and concurrency level.

## Verify

~~~powershell
& $python -m pytest -q
~~~

Tests run offline with MockJev and synthetic HTTP fixtures. See the [architecture](docs/architecture.md) and [roadmap](docs/roadmap.md).
