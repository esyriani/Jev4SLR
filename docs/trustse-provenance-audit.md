# TRUSTSE protocol and reference audit

The audit read the source files and SQLite snapshot without changing labels, eligibility criteria, or sample membership.

## Secondary and tertiary studies

Step 3 of [the supplied COT prompt](../data/trustse_COT.txt) explicitly excludes secondary and tertiary studies. The Jev adaptations inherit this rule. The available prompt files establish where the rule appears. They do not identify who introduced it or why.

Hou and Jansen's published exclusion criteria cover access to full text, peer review, language, and specific formats such as short papers and gray literature. The list omits a blanket ban on secondary studies. The authors explicitly added a systematic literature review by snowballing and cite Badampudi et al.'s software-component review in their synthesis of source-code availability as a trust factor. The blanket COT exclusion therefore differs from the published review practice. [Original review, Sections 3.2.3, 3.2.5 and Source Code Quality and Architecture](https://link.springer.com/article/10.1007/s10664-022-10238-y)

The current record `7c91e550-bd58-499f-859f-1cb6578a4e18` is Badampudi et al.'s systematic review. Both decision fields say Included, and its individual criterion fields are empty. This is a protocol inconsistency for interpreting that case. The controlled relevance treatment preserves the publication-type rule.

## Label stages

The [PostgreSQL dump](../data/results.sql) and [SQLite snapshot](../data/results.sqlite) match for all 451 TRUSTSE article IDs and both decision columns. Both columns already agree in the dump. The [TRUSTSE TSV](../data/trustse.csv) matches all 451 SQLite records on title, abstract, DOI, BibTeX, and both labels after normalizing line endings.

| Current labels in both columns | Articles |
| --- | ---: |
| Included | 91 |
| Excluded | 360 |

Every row records two reviewers and an empty mode. Inclusion rationales are empty. Exclusion rationales are populated for 106 of 360 excluded rows. The local [reference reader](../src/jev_screening/research.py) selects the requested column, and the [reference exporter](../scripts/export_reference_dataset.py) reads `ScreenedDecision`. Neither operation creates or copies values into the source columns.

The published review reports distinct title-and-abstract and full-text stages, followed by snowballing and 112 final manuscripts. Equality in the dump therefore establishes when the labels were already equal, while the upstream assignment of stages remains unresolved. No verified stage-level import mapping or adjudication history was available. The experiments measure agreement with the stored benchmark field `Articles.ScreenedDecision`. The field name alone cannot establish that all values came from title-and-abstract screening. [Original review, Sections 3.2.3–3.2.6](https://link.springer.com/article/10.1007/s10664-022-10238-y)

## Population counts

| Source | TRUSTSE records | Evidence |
| --- | ---: | --- |
| EASE AI-Data benchmark draft | 553 | Local `pub/26.06.EASE.AI-Data/paper/sections/4.bench.tex` lists 112 included and 441 excluded |
| Historical GPT-4 export | 530 per prompt | COT and SELECTION use the same 530 distinct IDs in [the export](../data/final_gpt4_data_parsed_2-30740.csv) |
| SRBench draft and current snapshot | 451 | Local `pub/26.ESEM.NIER/paper/sections/3.slrbench.tex` lists the same 91 included and 360 excluded records by count |
| Complete-text pool in the current snapshot | 430 | Twenty-one records lack abstracts, including three with an INCLUDE reference |

The historical CSV supplies experiment outcomes and article IDs. Its IDs have zero exact matches in the current SQLite dump, and it lacks title and DOI fields for alternate matching. The local drafts give population counts and general curation procedures but lack a TRUSTSE-specific row mapping or removal ledger. The 79-record gap therefore remains unresolved. The 21 missing abstracts account only for the filtering from 451 to 430.

The authors describe a stage-by-stage manuscript inventory in their replication package. Its Figshare landing page was available, but the download returned an empty response during this audit. An accessible copy of that inventory, the historical ID-to-article mapping, and the upstream TRUSTSE import rules are the evidence needed to resolve which stages the current labels represent and how the populations differ. [Authors' replication package](https://figshare.com/s/dadba2e7b3a6ab71ef18)
