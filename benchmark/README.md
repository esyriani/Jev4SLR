# Five-review screening benchmark

This public bundle contains aggregate evidence from 3,608 accepted Jev predictions on 1,804 records from TRUSTSE, BEHAVE, ESM_2, TESTNN, and DTCPS. The historical GPT-4-Turbo results are aggregate and unpaired. Jev used the pinned requested model `typesafe/jev-1.14` and returned build `typesafe/jev-1.14-20261014`.

| File | Contents |
| --- | --- |
| [cohorts.csv](cohorts.csv) | Curated population and reference totals per review |
| [protocol.json](protocol.json) | Verbatim instructions for each review and configuration, ordered native outcomes, model, and inclusive gates |
| [frozen-results.csv](frozen-results.csv) | All 20 Jev and historical operating points with aggregate classification and prefiltering metrics |
| [pooled-results.csv](pooled-results.csv) | Micro-aggregates for all five reviews, the four outside TRUSTSE, and the three added reviews |
| [retrospective-points.csv](retrospective-points.csv) | Exact observed exclusion gates and Pareto membership, with a blank gate at the zero-exclusion point |
| [matched-comparisons.csv](matched-comparisons.csv) | Historical workloads and false-negative budgets, matched Jev points, and dominance tests |
| [execution.csv](execution.csv) | Run-level accepted counts, duration, throughput, latency, usage and reported cost |
| [retrospective-curves.svg](retrospective-curves.svg) | Work Saved and evidence-loss curves, with the historical operating points |

Jev-Binary applies an exclusion probability of at least 0.91 to definite binary EXCLUDE predictions. Jev-FourWay applies a top-two margin of at least 0.46 to definite four-way EXCLUDE predictions. Both MAYBE outcomes, failed requests, and invalid predictions stay with human screeners. Work Saved includes every automatic exclusion. Evidence loss divides false negatives by all relevant reference records. Conventional classification metrics use definite classifications. [Metric definitions](../docs/evaluation-methodology.md)

The historical UK split is known for TRUSTSE. For the other reviews, blanks preserve unavailable class totals and dependent metrics. The frozen table gives the bounds allowed by each historical UK count. In the curve figure, open markers use the curation class totals and whiskers give the bounds. Retrospective points describe observed tradeoffs. The two frozen gates were set before benchmark inference.

TRUSTSE was used during development. The source annotations represent different screening stages across reviews, and historical article-level equivalence remains unverified. The original curation submissions supply the benchmark populations. The later SRBench release can contain different records and label encodings. [Pinned curation sources](https://github.com/geodes-sms/IFT3150-ProjetCurationMetadonnees/tree/2d7da508fe1a40de23af2c2eb2cda3d79318d7e3/Datasets) · [TRUSTSE provenance](../docs/trustse-provenance-audit.md) · [BEHAVE protocol](../docs/experiments/10-cross-slr.md) · [Additional review audits](../docs/experiments/10-transfer-extension.md)

The release includes counts, metrics, and reviewed protocol instructions. Article text, source labels, per-record predictions, raw responses, databases, and intermediate reports are held in the research workspace. With the verified private analysis available, regenerate this bundle into a fresh path with `python -m scripts.export_public_benchmark --output results/public-benchmark-replay`.
