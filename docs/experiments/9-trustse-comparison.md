# Increment 9 — Aggregate TRUSTSE comparison

The study uses the approved 530 complete-text curation records with 109 INCLUDE and 421 EXCLUDE references. E02 and E07 ran under the exact prompts, model, native definitions, and inclusive thresholds of the 8C manifest. The two benchmark runs share one frozen reference snapshot. Raw requests, responses, and attempts live in a dedicated benchmark SQLite database. The development database serves as a read-only protocol source.

The prespecified analysis applies the frozen gates. The retrospective analysis enumerates eligible score boundaries, compares their Pareto tradeoffs with the archived GPT-4-Turbo COT and SELECTION points, and reports matched evidence-loss and Work Saved targets. The denominators for operational analysis are the full 530 and 109 reference positives. Conventional metrics preserve the existing definitions, including excluding UK from TP, TN, FP, and FN.

The supplementary analysis excludes the 59 verified development counterparts, both candidates for the ambiguous record, and one other exact normalized title or DOI match. This leaves 468 records without an identified development link. Its results use the same frozen thresholds. The aggregate comparison acknowledges development overlap, the uncertain reference stage, and unverified historical article-level equivalence. [TRUSTSE provenance](../trustse-provenance-audit.md)

## Offline reproduction

Run from the repository root. Copy the immutable inputs, SQLite evidence, and telemetry to a fresh results directory before regenerating reports.

~~~powershell
$source = 'results/evaluation/9-trustse-comparison'
$replay = 'results/evaluation/9-trustse-comparison-replay'
$plan = Get-Content "$source/configuration-manifest.json" -Raw | ConvertFrom-Json -AsHashtable
$files = @('configuration-manifest.json', 'benchmark.sqlite', 'benchmark.sqlite.jev-execution.jsonl') + @($plan.immutable_files.Keys)
foreach ($file in $files) {
    $target = Join-Path $replay $file
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
    Copy-Item -LiteralPath (Join-Path $source $file) -Destination $target
}
python -m scripts.compare_trustse report --output $replay --test-results "$source/automated-tests.xml"
~~~

The `plan` phase checks the complete curation, score definitions, policy digest, article and reference hashes, and archived comparison inputs. It builds the isolated database and validates one title-and-abstract request per benchmark member per configuration. The authorized `run` phase uses concurrency 8 and the existing bounded retries. It verifies the stored request hashes on resume and skips accepted successes. A returned-build mismatch stops new dispatch and preserves the accepted evidence for review. Offline reporting requires no credential.

## Outputs

- [Completion report](../../results/evaluation/9-trustse-comparison/completion-report.md)
- [Frozen comparison and all metrics](../../results/evaluation/9-trustse-comparison/frozen-policy-effectiveness.csv)
- [Retrospective curves](../../results/evaluation/9-trustse-comparison/retrospective-tradeoffs.png)
- [Matched evidence-loss budgets](../../results/evaluation/9-trustse-comparison/matched-fn-budgets.csv)
- [Minimum evidence loss at matched Work Saved](../../results/evaluation/9-trustse-comparison/matched-work-saved.csv)
- [Supplementary frozen metrics](../../results/evaluation/9-trustse-comparison/supplementary-unseen-effectiveness.csv)
- [Execution telemetry and cost](../../results/evaluation/9-trustse-comparison/execution-summary.csv)
