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

The runner processes one request at a time and commits each completed attempt. Resume keeps accepted successes and retries transient failures within the saved budget. Give an intentional repeat a new experiment name. Authentication, permission, and payment errors stop the run. An interrupted in-flight request can have been billed before its response was saved.

The prediction export includes the backend, selected attempt, attempt count, status, and local human screening label. Export MockJev and OpenRouter experiments separately. Raw request and response evidence stays in SQLite for experiments and in JSON for single-article runs. Keep data, credentials, and results out of Git.

### Reproduce the E03 plan

Validate E03 against the existing sample and COT prompt. Compare the saved prompt hash, sample membership, and model with E01 and E02 before an authorized live run. Resume sends requests only for articles eligible under the saved attempt budget.

~~~powershell
& $python -m jev_screening run --name E03 --dataset TRUSTSE --prompt COT --sample $sample --model typesafe/jev-1.14 --primitive choice --choice-options 4 --dry-run
& $python -m jev_screening resume --name E03
~~~

## Evaluate stored predictions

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

Reports require complete predictions and human labels by default. Use `--allow-partial` for diagnostics. Paired comparisons check article IDs, backend, prompt, model, and reference snapshot. The common outcomes are INCLUDE, EXCLUDE, and UK. Binary agreement is undefined when a four-way report is paired.

An output directory contains `summary.csv`, `articles.csv`, `native-categories.csv`, and `confidence.csv`. Pairwise reports add `paired.csv`, `transitions.csv` stratified by human reference, and `baseline-errors.csv` for false positives and negatives from the first experiment. Use `--include-text` to include titles and abstracts in article-level and baseline error exports. Undefined metrics are blank in CSV.

Recall measures classification among articles with a definite decision. Retention recall also counts human INCLUDE articles marked UK as retained. The 50% human INCLUDE prevalence is a property of the diagnostic sample. Treat the cutoff sweep as exploratory. See the [metric definitions and limitations](docs/design-decisions.md#offline-effectiveness-evaluation).

## Verify

~~~powershell
& $python -m pytest -q
~~~

Tests run offline with MockJev and synthetic HTTP fixtures. See the [architecture](docs/architecture.md) and [roadmap](docs/roadmap.md).
