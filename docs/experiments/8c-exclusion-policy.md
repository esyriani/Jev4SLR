# Increment 8C — Frozen exclusion policies

E02 uses the binary exclusion probability. E07 uses the four-way top-two margin. The policy manifest records the exact inclusive thresholds, original prompt and model identities, native Choice outcome definitions, and fingerprints of the accepted development evidence. The exclusion-only routing policy is versioned separately from the existing symmetric evaluator. [Frozen manifest](../../results/evaluation/8c-trustse-exclusion-policy/frozen-policy-manifest.json)

## Reproduce the offline analysis

Run from the repository root with the project virtual environment and Matplotlib. Keep the accepted SQLite database, 8B shortlist and prediction export, 6C-PREP verified reference snapshots, 8A alignment artifacts, and historical matrices at their recorded locations. Use a fresh output directory for each replay.

~~~powershell
python -m pytest -q --junitxml "$env:TEMP/jev-8c-tests.xml"
python -m scripts.freeze_trustse_exclusion --test-results "$env:TEMP/jev-8c-tests.xml" --output results/evaluation/8c-trustse-exclusion-policy-replay
~~~

The analysis verifies the 8B evidence and the original references, reconstructs the same zero-cutoff decisions, and enumerates exact score boundaries among definite EXCLUDE articles. It keeps tied scores together and includes an explicit no-prefiltering point. The report includes both exploratory transfer directions and pooled false-negative budgets. The manifest's policy digest covers the selected policies and evidence separately from the freeze timestamp.

## Reports

- [Completion report](../../results/evaluation/8c-trustse-exclusion-policy/completion-report.md)
- [Score definitions](../../results/evaluation/8c-trustse-exclusion-policy/exclusion-score-definitions.md)
- [Policy selection and threshold transfer](../../results/evaluation/8c-trustse-exclusion-policy/policy-selection-report.md)
- [Work Saved–evidence loss frontiers](../../results/evaluation/8c-trustse-exclusion-policy/work-saved-evidence-loss.png)
- [Increment 9 execution plan](../../results/evaluation/8c-trustse-exclusion-policy/increment-9-execution-plan.md)

The approved benchmark has 530 complete-text curation records and shares development articles. The comparison uses aggregate historical evidence and stored benchmark references. It reports frozen-policy performance separately from retrospective operating points. [Reference provenance](../trustse-provenance-audit.md)
