# SRBench dataset inventory

The read-only census covers 32 datasets and 45,064 SQLite article rows. For each dataset, the [inventory CSV](../../results/evaluation/6c-prep/dataset-inventory.csv) records the source publication, label counts and prevalence, missing text and labels, exact agreement of the two decision columns, duplicate IDs, titles and DOIs, complete-text eligibility, available protocols, and historical population evidence. The [publication catalog](../../results/evaluation/6c-prep/dataset-publications.json) follows Supplementary Table 1. It lists 30 publications or protocol sources. The supplement marks LC and RL4SE as in progress. [SRBench paper](https://arxiv.org/abs/2609.30298) · [Public release and supplement](https://doi.org/10.5281/zenodo.20434525)

All 45,064 rows match the corresponding public TSVs on title, abstract, DOI, BibTeX, and both stored labels as multisets. Matching normalizes line endings and empty fields. The TSV keys repeat dataset names, so the comparison uses contents. It establishes release alignment and leaves upstream article-ID and screening-stage mappings unverified. All 32 datasets have equal screening and final values for every stored row. The two columns alone cannot establish the human review stage.

The inclusion and exclusion counts recognize the release's exact `Include`/`Exclude` and `Included`/`Excluded` spellings for the inventory. The strict eligibility columns use the application's existing `Included`/`Excluded` mapping. Eighteen datasets have zero supported labels under that mapping. The raw label counts and unsupported counts preserve the difference. Duplicate title and DOI counts are excess occurrences after trimming and case folding. For historical outcomes, the CSV reports unique article counts and exact ID overlap separately per prompt. The [TRUSTSE audit](../trustse-provenance-audit.md#population-counts) explains its 530-versus-451 discrepancy.

## Candidate decisions for Increment 6C

| Candidate | Review domain | Stored INCLUDE / total | Eligible title and abstract records | Decision |
| --- | --- | ---: | ---: | --- |
| BEHAVE | Behaviour-driven development | 87 / 447 (19.5%) | 444, including 87 INCLUDE | Approved for provenance work |
| ESM_2 | Adaptive interfaces for chronic disease management | 47 / 89 (52.8%) | 89, including 47 INCLUDE | Deferred small-corpus option |

The researcher approved BEHAVE only and asked to prioritize small datasets. The earlier CODECOMPR, MODELINGASSIST, and SECSELFADAPT candidates were set aside. ESM_2 would add a different domain and higher prevalence if a second candidate is later requested. Both populations have enough supported labels and complete text for balanced diagnostic sampling.

- The BEHAVE authors report 166 mapped papers and publish their citations, selections, and snowballing records. The historical outcome CSV contains 584 unique IDs per prompt, with zero exact ID overlap with the 447 current rows. The current corpus has 11 excess titles and eight excess DOIs. The [workbook reconciliation](#behave-reference-stage) found overlapping records with opposite decisions. [BEHAVE primary review](https://arxiv.org/abs/2305.05567) · [Author dataset](https://doi.org/10.5281/zenodo.7934235)
- ESM_2 has complete titles, abstracts, and supported labels on all 89 rows, with no duplicate IDs, titles, or DOIs. The published review analyzed 48 studies and supplies supplementary data. The one-study difference from the 47 positive labels in SRBench requires an article-level check. [ESM_2 primary review and supplement](https://link.springer.com/article/10.1007/s11257-023-09384-9)

The release has 32 PromptSR template configurations. BEHAVE and ESM_2 use the published `srbench.jinja` template and random baseline. They supply criteria and protocol provenance to review. The exact historical model prompts have not been established by those configurations. Sampling and inference remain outside 6C-PREP.

### BEHAVE reference stage

The author archive's checksums verified for all three workbooks. The citations sheet contains 601 titled rows and 584 distinct titles after Unicode normalization, case folding, and whitespace collapse. The final database-search sheet contains 148 titled rows. The snowballing sheet contains 19. Comparing these titles to SQLite gives the following row counts. Title-and-abstract matches use the same normalization and require a nonempty abstract.

| Author workbook | SQLite INCLUDE title matches | SQLite EXCLUDE title matches | INCLUDE title and abstract matches | EXCLUDE title and abstract matches |
| --- | ---: | ---: | ---: | ---: |
| `ALL_citations.xlsx` | 86 | 332 | 31 | 65 |
| `Included_set_of_papers.xlsx` | 86 | 7 | 29 | 1 |
| `Snowballing_results.xlsx` | 0 | 0 | 0 | 0 |

A punctuation-insensitive title check raises the final-selection matches to all 87 SQLite INCLUDE rows, representing 85 titles, and 10 SQLite EXCLUDE rows. At least one SQLite EXCLUDE has the same normalized title and abstract as an author-included record. Title similarity alone cannot establish identity in the presence of duplicates. The shared and conflicting records leave the stage of the imported labels unverified. An article-level crosswalk or the documented import and adjudication rules would resolve the discrepancy. [Author workbooks](https://doi.org/10.5281/zenodo.7934235)

## Reproduction

Run the census against the read-only SQLite source and the public release archives. The output must be a fresh path.

```powershell
python -m scripts.audit_datasets --database data/results.sqlite `
    --historical data/final_gpt4_data_parsed_2-30740.csv `
    --srbench-archive path/to/srbench.zip --promptsr-archive path/to/promptsr.zip `
    --publication-catalog results/evaluation/6c-prep/dataset-publications.json `
    --output results/evaluation/6c-prep/dataset-inventory-replay.csv
```

The downloaded archives matched the release MD5 values. SHA-256 values were `ff7f434bcd055898b7993667525b4c883f0155187d5632c4dc9c7444d3c02abd` for `srbench.zip`, `75f6d0f4ab41651a7ee1f6fdcf60aad218ba2e79150e03efdca1a646afa86d5d` for `promptsr.zip`, and `7ce105ac5d46e92d6a7b805a1873e1e042304d50b0e55c737f0dd3979ad3b689` for `supplementary.zip`.
