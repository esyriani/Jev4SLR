# Cross-SLR extension · ESM_2, TESTNN and DTCPS

The six prepared experiments reuse the frozen E02 binary Choice gate (definite EXCLUDE and `p_E ≥ 0.91`) and E07 four-way Choice gate (definite EXCLUDE and top-two margin `≥ 0.46`). They use `typesafe/jev-1.14`, expected build `typesafe/jev-1.14-20261014`, and concurrency 8. Each article supplies its title and abstract. Reference labels remain local. Both MAYBE outcomes retain the article.

## Cohorts and references

| Review | Submitted | Eligible | INCLUDE / EXCLUDE | Reference provenance |
| --- | ---: | ---: | ---: | --- |
| ESM_2 | 114 | 114 | 61 / 53 | The author workbook's `Abstract` sheet has 61 In and 53 Ex. The submitted records are tagged snowballing. The later worksheet and published final corpus represent different stages. |
| TESTNN | 175 | 175 | 85 / 90 | The submission combines 105 database-search and 70 snowballing records. Its labels trace to Stage 4 and Stage 5 selection. The workbook has 27 and 56 selected rows, compared with 28 and 57 submitted positives. |
| DTCPS | 402 | 401 | 134 / 267 | The curation uses the workbook's title-and-abstract decisions after duplicate removal. One submitted EXCLUDE record lacks an abstract. The full-text column represents a later stage. |

Auditing the original submitted records against the author workbooks corroborated 107 ESM_2, 162 TESTNN, and 391 DTCPS labels by title or DOI. Seven ESM_2, 12 TESTNN, and 10 DTCPS records lacked a match under the audit rules. One TESTNN snowballing record has a conflicting source indication. The plans preserve the submitted labels and record these limits. Source workbooks, curation code and audit fingerprints are archived under `data/reference/cross-slr-extension/`. [Pinned submission and curation workbooks](https://github.com/geodes-sms/IFT3150-ProjetCurationMetadonnees/tree/2d7da508fe1a40de23af2c2eb2cda3d79318d7e3/Datasets)

The historical outcome export has 114, 175, and 401 records per prompt for ESM2, TESTNN and DTCPS respectively. The definite confusion counts for all six historical runs agree with their corresponding aggregate rows in the GPT-4-Turbo workbook. The plans retain each baseline's observed TP, TN, FP, FN and UK counts. Historical UK class splits remain unverified. Metrics that require those splits remain unavailable in the observed tables. Separately labeled conditional rows use the curation class totals. The comparison is aggregate and unpaired. [ESM_2 baseline](../../results/evaluation/10-cross-slr/ESM_2/historical-aggregate-metrics.csv) · [TESTNN baseline](../../results/evaluation/10-cross-slr/TESTNN/historical-aggregate-metrics.csv) · [DTCPS baseline](../../results/evaluation/10-cross-slr/DTCPS/historical-aggregate-metrics.csv)

## Prompts

The adapted prompts use the review definitions, research questions and eligibility criteria from the primary papers and the submitted curation metadata. The E02 task still asks about retention for full-text screening. The E07 task still asks whether available evidence justifies automatic exclusion. Both use the established leniency and the exact native outcome definitions from the frozen plan. The archived wording of the historical GPT-4-Turbo requests remains unverified.

- ESM_2 covers adaptive interfaces in eHealth for chronic disease and preserves the review's publication, language, version and interface exclusions. [Review protocol](https://link.springer.com/article/10.1007/s11257-023-09384-9)
- TESTNN covers testing or verification for modern neural-network-based safety-critical control software and preserves the review's explicit allowance for short, in-progress and preprint studies. [Review protocol](https://arxiv.org/abs/1910.06715)
- DTCPS preserves the live-data coupling requirement, the existing testing technique criterion, the publication and language requirements, and the two quality checks. [Review protocol](https://doi.org/10.1016/j.infsof.2022.107145)

The exact adapted prompts are stored beside each manifest under `results/evaluation/10-cross-slr/<review>/prompts/`. [Review adaptation inputs](10-transfer-protocols)

## Manual execution

The 690 eligible articles require 1,380 initial requests. At concurrency 8 the planning estimate is roughly 72 seconds of execution and US$0.060, before retries. The estimate scales TRUSTSE timing and output token measurements by request count and adjusts input tokens using request byte lengths.

~~~powershell
Set-Location 'D:\Documents\UdM\sms\dev\scripts\Jev4SLR'
$Python = '.\.venv\Scripts\python.exe'
& $Python -m scripts.cross_slr_benchmark validate
if ($LASTEXITCODE -ne 0) { throw 'Benchmark validation failed.' }

$JevKeyLine = Get-Content -LiteralPath '.env' |
    Where-Object { $_ -match '^\s*(?:export\s+)?OPENROUTER_API_KEY\s*=' } |
    Select-Object -First 1
if (-not $JevKeyLine) { throw 'OPENROUTER_API_KEY is missing from .env.' }
$env:OPENROUTER_API_KEY = ($JevKeyLine -split '=', 2)[1].Trim().Trim('"').Trim("'")
Remove-Variable JevKeyLine
if ([string]::IsNullOrWhiteSpace($env:OPENROUTER_API_KEY)) { throw 'OPENROUTER_API_KEY is empty.' }

$Summary = "results/evaluation/10-cross-slr/transfer-$(Get-Date -Format 'yyyyMMdd-HHmmss').csv"
& $Python -m scripts.cross_slr_benchmark run --concurrency 8 --summary $Summary
& $Python -m scripts.cross_slr_benchmark status
~~~

The runner skips the completed TRUSTSE and BEHAVE experiments. Completion means both configurations show `114/114` for ESM_2, `175/175` for TESTNN and `401/401` for DTCPS. Use `run --dataset ESM_2` to run a single review, and `resume` after an interruption. The runner persists accepted responses and skips them on resumption.

## Completed aggregate analysis

The researcher executed all six added runs. The offline analysis verified the 1,380 new responses and reused the earlier TRUSTSE and BEHAVE evidence. It evaluated the frozen gates and the exact retrospective curves. Summaries cover all five reviews, the four reviews outside TRUSTSE, and the three added reviews. The archived two-review report is independently reproducible. [Expanded completion report](../../results/evaluation/10-cross-slr/analysis-expanded/completion-report.md) · [Frozen metrics](../../results/evaluation/10-cross-slr/analysis-expanded/frozen-policy-effectiveness.csv) · [Retrospective curves](../../results/evaluation/10-cross-slr/analysis-expanded/retrospective-curves.svg)

Run the offline analysis against the completed databases with Matplotlib installed. Use a fresh output path.

~~~powershell
& $Python -m scripts.analyze_cross_slr --include-transfer --output 'results/evaluation/10-expanded-replay' --test-results 'results/evaluation/10-cross-slr/automated-tests-expanded-analysis.xml'
~~~

### Offline reproduction

Rebuild into a fresh directory using the audited private inputs.

~~~powershell
foreach ($Review in 'ESM_2', 'TESTNN', 'DTCPS') {
    & $Python -m scripts.prepare_cross_slr prepare --dataset $Review --output "results/evaluation/10-transfer-replay/$Review"
    if ($LASTEXITCODE -ne 0) { throw "$Review preparation failed." }
}
& $Python -m scripts.cross_slr_benchmark validate --root 'results/evaluation/10-transfer-replay'
~~~
