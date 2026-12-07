# Increment 8B — Jev candidate configurations

The development study uses the persisted D1 and D2 samples. E08 registers binary SELECTION and E09 registers four-way SELECTION. E08 uses the researcher-supplied instructions byte for byte. E09 replaces the final question with the exact E03-MAYBE response instructions. Both preserve the original domain text, research questions, criteria, leniency, and explicit ANY-exclusion condition. Each preserves the native descriptions and order of its same-primitive COT comparator. [Source audit](../prompt-strategy-audit.md) · [Exact adaptation diffs](../../results/evaluation/8b-trustse-selection/prompt-diffs.md)

The curation script derives the screening decision from the spreadsheet's `SLR paper?` flag and copies it to the final column. The publication describes multiple screening stages. Agreement here uses the stored benchmark reference. [Reference provenance](../trustse-provenance-audit.md#label-stages)

## Reproduce the offline reports

From the repository root, copy the reviewed manifest into a fresh result directory and read the saved predictions and execution telemetry.

~~~powershell
$source = 'results/evaluation/8b-trustse-selection'
$destination = 'results/evaluation/8b-trustse-selection-replay'
New-Item -ItemType Directory -Path $destination
Copy-Item "$source/configuration-manifest.json" $destination
python -m scripts.selection_trustse report --output $destination
~~~

The report command checks all four new accepted request sets against the dry-run fingerprints and verifies the prior experiments against their saved prediction and reference hashes. It compares both SELECTION configurations with their same-primitive COT counterparts, then consolidates all eight configurations under the existing evaluator. The Pareto analysis uses exact observed confidence boundaries and inclusive gates. Matched Work Saved holds the allowable number of false negatives at 0, 1, 2, or 3 across the pooled 60 articles.

The `plan` phase validates and registers E08, E08-D2, E09, and E09-D2 before displaying the dry-run counts. The live `run` phase requires authorization and `OPENROUTER_API_KEY`, resumes only those registered plans, and skips saved successes. The execution manifest specifies concurrency 8 and the pinned Jev model. Historical E02–E07 runs serve as stored comparators.

## Evidence and scope

- [Completion report](../../results/evaluation/8b-trustse-selection/completion-report.md)
- [Effectiveness by sample and pooled](../../results/evaluation/8b-trustse-selection/native-effectiveness.csv)
- [Exact prefiltering frontiers](../../results/evaluation/8b-trustse-selection/work-saved-evidence-loss.png)
- [8C shortlist and prediction fingerprints](../../results/evaluation/8b-trustse-selection/shortlist.json)

Increment 8C selects and freezes a policy on development data. Increment 9 evaluates the frozen policy on the approved 530 complete-text curation records, with 109 INCLUDE and 421 EXCLUDE. Compare aggregate metrics and retrospective Jev curves with the two archived GPT-4-Turbo operating points. Disclose overlap with development and the unverified historical article-level equivalence.
