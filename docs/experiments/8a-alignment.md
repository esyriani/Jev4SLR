# Increment 8A — TRUSTSE comparative alignment

The historical COT and SELECTION archive contains the same 530 IDs for both strategies. The public curation release independently contains 530 complete-text records with the same 109 INCLUDE and 421 EXCLUDE counts. Its keys are distinct from the historical UUIDs. Both local TRUSTSE CSVs are exports of the revised 451-record corpus. The researcher subsequently approved the 530 curation records for aggregate evaluation. A UUID-to-article crosswalk would be required for paired analysis, which is outside the current scope. [Increment 8B](8b-selection.md)

## Reproduce the audit

From the repository root, run the read-only audit with a fresh output directory.

~~~powershell
python -m scripts.audit_trustse_alignment --curation data/reference/trustse-curation/TrustSE.tsv --curation-sent data/reference/trustse-curation/TrustSE-sent.tsv --context data/reference/trustse-curation/study-evidence.json --output results/evaluation/8a-trustse-alignment-replay
~~~

The default inputs are the existing research SQLite file, both revised exports, the historical outcome CSV, and the supplied historical confusion matrices. Supply a distinct candidate with `--original PATH` if the historical article corpus becomes available. The command checks exact historical IDs, row cardinality, raw reference mapping, consistency against definite outcomes, and both aggregate UK class totals. An original source with a different ID namespace requires an independently verified crosswalk before it can establish comparative membership.

The public curation copies come from commit `2d7da508fe1a40de23af2c2eb2cda3d79318d7e3`. The input files are `Datasets/TrustSE/TrustSE.tsv`, `Datasets/_Datasets Sent/TrustSE.tsv`, and the source workbook in `Datasets/TrustSE/TrustSE-source.xlsx`. The SHA-256 values for the TSVs are in the output manifest. The local study notes record the relevant manuscript and workbook hashes and the two GPT-4-Turbo project IDs. [Public curation repository](https://github.com/geodes-sms/IFT3150-ProjetCurationMetadonnees/tree/2d7da508fe1a40de23af2c2eb2cda3d79318d7e3/Datasets/TrustSE)

To redo the reference-stage inspection, compare the curation TSV's screened labels to the titles in the source workbook's `Selected manuscripts` and `slr` sheets after Unicode NFC normalization, case folding, and whitespace collapse. Inspect `SIMPLESELECTCOT!A54:AI55` in `promptslr_analysis/features/GPT-4-Turbo Results.xlsx` for the definite counts and configuration metadata. The manuscript's `prefilter.tex` describes confidence-based retention, and `screentime.tex` identifies the study's model build. The per-article outcome archive provides historical categories without raw scores. The exact cutoff used to generate those categories is still missing.

## Evidence rules

- Matching starts with the exact article ID, then a normalized DOI and exact normalized title. Reciprocal unique title and BibTeX evidence can resolve repeated DOI candidates. Conflicting DOI values, unresolved duplicates, and approximate title matches remain for manual review. Article text comparisons ignore Unicode composition and whitespace only when classifying formatting changes.
- Frozen snapshots hold exact stored reference labels and inference content. The curation snapshot identifies a candidate source, and the revised snapshot identifies the local research population. The manifest also binds the historical outcome IDs, article mapping, and known development membership. Its logical research fingerprints exclude SQLite execution tables.
- The historical outcome data support the five collapsed categories for both strategies. A definite category encodes its mapped gold class. Across both strategies, 472 individual labels can be recovered. The 58 articles marked UK by both account for the remaining 11 INCLUDE and 47 EXCLUDE labels under the supplied aggregate totals. Their individual assignments remain unavailable. The aggregate MAYBE splits and the missing raw scores remain separate.
- Population fields with unresolved identity or eligibility use a blank CSV value and JSON null. An empty verified match list reports zero established matches. The independence check excludes unresolved correspondence and potential development duplicates.

## Reports

- [Dataset alignment and reference stage](../../results/evaluation/8a-trustse-alignment/dataset-alignment-report.md)
- [Historical GPT-4-Turbo evidence](../../results/evaluation/8a-trustse-alignment/historical-gpt4-artifact-inventory.md)
- [Prompt provenance](../../results/evaluation/8a-trustse-alignment/prompt-provenance-report.md)
- [Comparative evaluation readiness](../../results/evaluation/8a-trustse-alignment/comparative-evaluation-readiness.md)
- [Frozen input and output fingerprints](../../results/evaluation/8a-trustse-alignment/reference-snapshot-manifest.json)
