"""Render the reports in the TRUSTSE comparative alignment audit."""

from collections import Counter


def narrative(audit, context):
    inventory = audit["inventory"]
    revised = inventory[0]
    curation = next((r for r in inventory if r["population"] == "public_curation"), None)
    historical = len(audit["historical"])
    include, exclude = audit["common_gold"]
    known = audit["encoded_references"]
    pop = {row["population"]: row["count"] for row in audit["populations"]}
    historical_links = len({row["source_article_id"] for row in audit["mapping"]
                            if row["comparison"] == "historical_outcome_ids_to_revised" and row["status"] == "matched"})
    verification = "verified against the original corpus" if audit["comparable"] else "unverified against an original corpus"
    mapping_lines = ["| Scope | One-to-one matches | Ambiguous source records | Unmatched source records | Unlinked revised records |",
                     "| --- | ---: | ---: | ---: | ---: |"]
    for scope in dict.fromkeys(row["comparison"] for row in audit["mapping"]):
        candidates = [row for row in audit["mapping"] if row["comparison"] == scope]
        counts = {status: len({row["source_key"] for row in candidates if row["status"] == status})
                  for status in ("matched", "ambiguous", "unmatched")}
        mapping_lines.append(f"| {scope} | {counts['matched']} | {counts['ambiguous']} | {counts['unmatched']} | "
                             f"{revised['rows'] - counts['matched']} |")
    mapping = "\n".join(mapping_lines)
    stats = Counter(row["difference"] for row in audit["content"] if row["field"] in ("title", "abstract"))
    curation_matched = [row for row in audit["mapping"] if row["comparison"] == "public_curation_to_revised"
                        and row["status"] == "matched"]
    curation_dev = sum(row["revised_development"] for row in curation_matched)
    ambiguous_dev = {row["revised_article_id"] for row in audit["development"]
                     if row["comparison"] == "public_curation_to_revised" and row["status"] == "ambiguous"}
    curation_text = ""
    if curation:
        corroboration = ("The second public TSV has the same content multiset. " if audit["curation_same_as_sent"] else "")
        curation_text = (
            f"The public curation release has {curation['rows']} records and {curation['unique_ids']} distinct local keys. "
            f"Its two label columns agree on {curation['include']} INCLUDE and {curation['exclude']} EXCLUDE. "
            f"Removing {curation['missing_abstracts']} records with missing abstracts leaves {curation['suggested_eligible']} "
            f"complete-text records ({curation['eligible_include']} INCLUDE, {curation['eligible_exclude']} EXCLUDE). "
            + corroboration + "Those counts provide a candidate population for the historical run. Its keys belong to a different "
            "namespace and the outcome export carries no DOI or title. A crosswalk is required to establish membership. "
            "[Curation source](https://github.com/geodes-sms/IFT3150-ProjetCurationMetadonnees/tree/2d7da508fe1a40de23af2c2eb2cda3d79318d7e3/Datasets/TrustSE)"
        )
    picked = "\n".join(f"| {m['prompt']} | {m['csv_TP']} | {m['csv_TN']} | {m['csv_FP']} | {m['csv_FN']} | "
                       f"{m['csv_UK']} | {m['UK_POS']} | {m['UK_NEG']} | {m['uk_reference_unresolved']} |"
                       for m in audit["historical_metrics"])
    legacy = "\n".join(f"- LLM ID {r['model_id']}, project {r['project_id']}, {r['rows']} revised records, "
                       f"{r['raw_output_rows']} raw outputs and {r['confidence_rows']} confidence fields."
                       for r in audit["legacy"])
    documents = {
        "dataset-alignment-report.md": f"""# TRUSTSE dataset alignment

## Source populations

The historical outcome archive contains {historical} unique identifiers. The COT and SELECTION ID sets {'are identical' if audit['same_membership'] else 'differ'}. The supplied gold totals are {include} INCLUDE and {exclude} EXCLUDE, **{verification}**.

The local TRUSTSE corpus exports were checked against the revised SQLite content multiset. The SQLite corpus has {revised['rows']} records and {revised['unique_ids']} unique IDs, with {revised['include']} INCLUDE and {revised['exclude']} EXCLUDE ({revised['inclusion_prevalence']:.1%} included). Both stored label columns agree in the current snapshot. SQLite supplies the revised article identifiers. The exports supply additional publication metadata when exact content and label signatures uniquely support the metadata join. Of the current records, {revised['missing_abstracts']} missing abstracts account for the reduction to {revised['suggested_eligible']} eligible records. [Inventory of fields, keys, and metadata](dataset-inventory.csv)

{curation_text}

## Article correspondence

{mapping}

Exact article ID takes precedence. The next checks are exact normalized DOI and exact normalized title. For repeated DOIs, reciprocal exact title and BibTeX can uniquely identify a pair. Exact title, authors and year can provide additional bibliographic evidence. A conflicting DOI blocks a title-only match. Approximate title similarity only proposes candidates. Reference labels play no role in matching. Source keys in the mapping identify records within each named comparison.

Accepted matches have {stats['formatting_only']} formatting-only and {stats['substantive']} substantive title or abstract field changes, plus {stats['presence_changed']} presence changes. The label export has {len(audit['references'])} changed source or revised reference fields across accepted links. Ambiguous duplicates are outside those totals. Unmatched public and unlinked revised records are potential removals or additions relative to the public curation release. They cannot establish changes relative to the historical outcome population. [Mapping](original-revised-article-mapping.csv) · [Unresolved records](unmatched-and-ambiguous-articles.csv) · [Content differences](article-content-differences.csv) · [Reference differences](reference-label-differences.csv)

## Development overlap

The two persisted samples and the experiment registry identify {pop['revised_development']} revised development articles. The curation mapping confirms {curation_dev} of those counterparts and flags {len(ambiguous_dev)} for manual verification. The historical archive has {historical_links} exact-ID links to the revised corpus and {pop['historical_verified_development_matches']} verified links to prior development. Those counts establish a lower bound on overlap. The {pop['revised_eligible_outside_development']} revised eligible records outside known development have no established historical baseline coverage. An unknown population count is blank in the CSV and null in the JSON. [Development overlap](development-data-overlap.csv) · [Frozen populations](evaluation-populations.json)

## Reference stages

The published review describes separate title-and-abstract and full-text quality screening, followed by snowballing and 112 final manuscripts. The curation release's screening and final fields agree row for row, as do the revised fields. These matches do not identify the stage used for the historical benchmark. {context.get('reference_stage_observation', '')} Use “agreement with the stored benchmark references” until the label provenance is established. [Original review, sections 3.2.3–3.2.6](https://link.springer.com/article/10.1007/s10664-022-10238-y)

[Reproduction and evidence policy](../../../docs/experiments/8a-alignment.md) · [Snapshot manifest](reference-snapshot-manifest.json)
""",
        "historical-gpt4-artifact-inventory.md": f"""# Historical GPT-4-Turbo evidence

| Prompt | TP | TN | FP | FN | UK | UK_POS from aggregates | UK_NEG from aggregates | UK references unresolved at article level |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{picked}

The five collapsed categories are reconstructed directly from the outcome CSV. The last two class-specific UK counts use the researcher-supplied confusion matrices. The result spreadsheet confirms the reported definite counts for both prompting strategies. {context.get('model_observation', '')}

Across the two exports, definite categories encode {known['INCLUDE']} consistent positive and {known['EXCLUDE']} consistent negative references, with {len(audit['label_conflicts'])} conflicting references. The remaining IDs have no individual reference recoverable from those categories. An archived UK is a post-processing outcome. The research protocol describes retaining outcomes below its confidence threshold, and the researcher identified UK as below threshold. The run-specific numeric cutoff and native outputs remain unverified. The archived directional MAYBE totals do not establish any article's raw decision or confidence.

{context.get('prediction_workbook_observation', '')}

## Separate SQLite results

The source database's LLMDecisions table has {audit['legacy_overlap']} exact article IDs in common with the historical export. Its revised TRUSTSE results form a separate run.

{legacy or '- No revised LLMDecisions records.'}

All existing metrics were recomputed with the shared evaluator. No confidence values, native outcomes, or missing reference assignments were imputed. [Metrics](historical-gpt4-metrics.csv) · [Normalized historical outcomes](normalized-historical-predictions.csv)
""",
        "prompt-provenance-report.md": """# TRUSTSE screening protocol provenance

| Artifact class | Available material |
| --- | --- |
| Researcher-supplied historical sources | Original COT and SELECTION wording, independently fingerprinted in the source audit |
| Existing Jev adaptations | Binary and four-way COT, plus the archived thematic and exclusion-oriented variants |
| Reconstructed source | The manuscript's illustrative SELECTION layout and historical configuration identifiers support structure only |
| Publication-aligned source | The original SLR publishes eligibility and study-selection procedures. No publication-aligned Jev prompt was prepared in 8A. |

The researcher-supplied SELECTION text provides a usable source for later adaptation. An exact GPT-4 request envelope, serialization instructions for the historical execution, and archived prompt hashes were unavailable. The curation TSVs add article metadata and human decisions. They contain no transmitted prompt. The public PromptSR TRUSTSE example belongs to the random-baseline release.

The historical COT and SELECTION texts both exclude secondary and tertiary work. The published review did not use that blanket rule and included a secondary study through snowballing. The publication also required full-text access and peer review and favored the most recent overlapping study. Those conditions are not explicit in the supplied prompt texts. Preserve these methodological distinctions during configuration selection. [Source and request audit](../../../docs/prompt-strategy-audit.md) · [Original review, sections 3.2.3 and 3.2.5](https://link.springer.com/article/10.1007/s10664-022-10238-y)
""",
        "comparative-evaluation-readiness.md": f"""# Comparative evaluation readiness

| Analysis | Historical evidence and requirement |
| --- | --- |
| Conventional classification metrics | Available as historical descriptive metrics from the supplied counts, with UK excluded from TP, TN, FP, and FN. |
| Work Saved, evidence loss, and retention recall | Available at the archived operating point for each strategy on the full historical population. |
| Confidence sweeps and ranking | Require article-level confidence and native decisions on the historical population. |
| Work Saved at matched evidence loss | The two archived points are available. A matched comparison requires shared-population Jev predictions and a frozen Jev policy. A historical curve requires raw scores and decisions. |
| Paired article-level comparison | Outcome IDs and thresholded categories exist for GPT-4-Turbo. Pairing requires the verified article and reference crosswalk. |
| Independent held-out comparison | Requires verified historical eligibility, a development crosswalk and historical outcomes for the same held-out articles. The count is currently {pop['historical_verified_unseen_eligible'] if pop['historical_verified_unseen_eligible'] is not None else 'unverified'}. |
| Statistical uncertainty | The archive supports exact descriptive counts and rates for its finite population. Paired or held-out uncertainty estimates require matched independent evidence and a prespecified analysis. |

## Candidate populations

- **Full historical.** Original membership and references are {verification}. A future full-corpus comparison must disclose the development overlap.
- **Independent.** Prefer previously unseen title-and-abstract-eligible articles from the verified historical cohort, with shared stored references and archived GPT-4-Turbo outcomes. Resolve ambiguous matches before making independence claims.
- **Complete text.** Recompute the historical points on the exact filtered IDs. The revised 430 and public curation complete-text subset cannot be used against the unfiltered historical aggregates without verified linkage.
- **Operational corpus.** The existing operational metrics already distinguish execution coverage, classification coverage, and UK. A study that counts eligible and ineligible historical records together would need verified full membership and an approved handling rule for articles without suitable inputs.

## Increment 8B

Use only the existing D1/D2 development evidence to predeclare a small set of candidate Jev configurations. Consider the established title-and-abstract binary and four-way Choice configurations and whether SELECTION supplies a practically useful protocol difference. Keep the final evaluation population untouched. Obtain the historical UUID-to-article crosswalk, exact gold-label provenance, and raw GPT-4-Turbo scores and decisions where available before choosing the comparative cohort. No 8B experiment was run here.
""",
    }
    return documents
