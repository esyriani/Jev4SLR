# TRUSTSE protocol and reference audit

The audit read the source files and SQLite snapshot without changing labels, eligibility criteria, or sample membership.

## Secondary and tertiary studies

Step 3 of [the supplied COT prompt](../data/trustse_COT.txt) explicitly excludes secondary and tertiary studies. The Jev adaptations inherit this rule. The available prompt files establish where the rule appears. They do not identify who introduced it or why.

Hou and Jansen's published exclusion criteria cover access to full text, peer review, language, and specific formats such as short papers and gray literature. The list omits a blanket ban on secondary studies. The authors explicitly added a systematic literature review by snowballing and cite Badampudi et al.'s software-component review in their synthesis of source-code availability as a trust factor. The blanket COT exclusion therefore differs from the published review practice. [Original review, Sections 3.2.3, 3.2.5 and Source Code Quality and Architecture](https://link.springer.com/article/10.1007/s10664-022-10238-y)

The current record `7c91e550-bd58-499f-859f-1cb6578a4e18` is Badampudi et al.'s systematic review. Both decision fields say Included, and its individual criterion fields are empty. This is a protocol inconsistency for interpreting that case. The controlled relevance treatment preserves the publication-type rule.

## Label stages

The [PostgreSQL dump](../data/results.sql) and [SQLite snapshot](../data/results.sqlite) match for all 451 TRUSTSE article IDs and both decision columns. Both columns already agree in the dump. The newly supplied corpus export is byte-identical to the earlier TSV. Its 451 rows match the SQLite records as a multiset of title, abstract, DOI, BibTeX, and both labels after normalizing line endings and empty fields. The export repeats one `key` value across all rows, so the verification used record contents. [New corpus export](../data/trustse/trustse.csv) · [Earlier export](../data/trustse.csv)

| Current labels in both columns | Articles |
| --- | ---: |
| Included | 91 |
| Excluded | 360 |

Every row records two reviewers and an empty mode. Inclusion rationales are empty. Exclusion rationales are populated for 106 of 360 excluded rows. The local [reference reader](../src/jev_screening/research.py) selects the requested column, and the [reference exporter](../scripts/export_reference_dataset.py) reads `ScreenedDecision`. Neither operation creates or copies values into the source columns.

The published review reports distinct title-and-abstract and full-text stages, followed by snowballing and 112 final manuscripts. Equality in the dump therefore establishes when the labels were already equal, while the upstream assignment of stages remains unresolved. No verified stage-level import mapping or adjudication history was available. The experiments measure agreement with the stored benchmark field `Articles.ScreenedDecision`. The field name alone cannot establish that all values came from title-and-abstract screening. [Original review, Sections 3.2.3–3.2.6](https://link.springer.com/article/10.1007/s10664-022-10238-y)

## Historical aggregate reference

The researcher supplied COT and SELECTION matrices with 530 decisions each. Their TP, TN, FP, FN, and collapsed UK counts match the historical outcome export. The supplied matrices also distinguish MAYBE_INCLUDE from MAYBE_EXCLUDE and establish the corresponding gold-label counts in each row. [Archived matrices](../data/reference/trustse-historical/confusion-matrices.csv) · [Corroborating outcome export](../data/final_gpt4_data_parsed_2-30740.csv)

Both MAYBE rows contribute to UK. `UK_POS` sums the gold INCLUDE column across the two rows, and `UK_NEG` sums the gold EXCLUDE column. The metrics use the existing evaluation definitions on the supplied counts. Classification recall and specificity use definite outcomes. Retention recall and prefiltering loss include UK in the relevant-article denominator. [Computed metrics](../data/reference/trustse-historical/metrics.csv) · [Archive provenance](../data/reference/trustse-historical/provenance.json)

These aggregate artifacts are stored outside the Jev experiment registry and evaluation exports. The supplied evidence leaves article-level gold and MAYBE assignments, confidence values, execution metadata, and exact SELECTION wording unresolved. D1 and D2 remain balanced development samples, and Increment 6B remains suspended pending the historical SELECTION prompt. [Prompt strategy audit](prompt-strategy-audit.md)

## Population counts

| Source | INCLUDE | EXCLUDE | Total |
| --- | ---: | ---: | ---: |
| EASE AI-Data benchmark draft | 112 | 441 | 553 |
| Historical COT and SELECTION, per prompt | 109 | 421 | 530 |
| Current snapshot and corpus export | 91 | 360 | 451 |
| Current complete-text pool | 88 | 342 | 430 |

The historical population exceeds the current snapshot by 79 records in total, with 18 more INCLUDE labels and 61 more EXCLUDE labels. These are differences between source totals. The historical outcome CSV has zero exact article-ID matches with the current SQLite snapshot and lacks titles and DOIs for alternate matching. The local drafts describe general curation and give population counts, but the TRUSTSE-specific mapping, removal reasons, and reference stages remain unresolved. The 21 missing abstracts explain the separate reduction from 451 to 430 within the current snapshot.

The authors describe a stage-by-stage manuscript inventory in their replication package. Its Figshare landing page was available, but the download returned an empty response during this audit. An accessible copy of that inventory, the historical ID-to-article mapping, and the upstream TRUSTSE import rules are the evidence needed to resolve which stages the current labels represent and how the populations differ. [Authors' replication package](https://figshare.com/s/dadba2e7b3a6ab71ef18)
