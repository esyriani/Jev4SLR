"""Generate the offline Increment 8A TRUSTSE comparative-evidence audit."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from pathlib import Path

from jev_screening import evaluation, reference_snapshots as snapshots, research
from jev_screening.comparative_alignment import Record, align, doi_key, field_difference, formatting, title_key
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest

DATA = Path("data")
PROMPTS = ("COT", "SELECTION")
GOLD = {"TP": "INCLUDE", "FN": "INCLUDE", "TN": "EXCLUDE", "FP": "EXCLUDE"}
OUTCOME = {"TP": "INCLUDE", "FP": "INCLUDE", "TN": "EXCLUDE", "FN": "EXCLUDE", "UK": "UK"}
CONTENT = ("title", "abstract", "doi", "bibtex", "authors", "year", "venue")
MAP_FIELDS = ("comparison", "source_key", "source_article_id", "revised_article_id", "status", "method",
              "matching_value", "similarity", "revised_complete_text", "revised_development")


def csv_rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        delimiter = "\t" if "\t" in stream.readline() else ","
        stream.seek(0)
        reader = csv.DictReader(stream, delimiter=delimiter)
        return tuple(reader.fieldnames or ()), list(reader)


def read_corpus(path):
    fields, rows = csv_rows(path)
    names = {f.casefold(): f for f in fields}
    columns = {
        "article_id": ("article_id", "key", "id"),
        "screening": ("screened_decision", "screeneddecision", "decision", "reference_decision"),
        "final": ("final_decision", "finaldecision"),
        "year": ("year", "pub_date", "publication_year"),
        "venue": ("venue", "pub_venue", "journal"),
    }
    selected = {key: next((names[name] for name in columns.get(key, (key,)) if name in names), None)
                for key in Record.__dataclass_fields__}
    if not selected["title"] or not selected["abstract"]:
        raise ValueError(f"{path} must supply title and abstract columns.")
    records = {str(i): Record(**{key: row.get(col) for key, col in selected.items()})
               for i, row in enumerate(rows, 2)}
    return records, fields, selected


def article_key(row):
    return tuple((getattr(row, key) or "").replace("\r\n", "\n").replace("\r", "\n")
                 for key in ("title", "abstract", "doi", "bibtex", "screening", "final"))


def corpus_key(records):
    return Counter(article_key(row) for row in records.values())


def with_export_metadata(revised, exported):
    """Join publication metadata only when the record content and labels match."""
    values = defaultdict(set)
    for row in exported.values():
        values[article_key(row)].add((row.authors, row.year, row.venue))
    joined = {}
    for key, row in revised.items():
        candidates = values.get(article_key(row), ())
        if len(candidates) == 1:
            authors, year, venue = next(iter(candidates))
            row = replace(row, authors=row.authors or authors, year=row.year or year, venue=row.venue or venue)
        joined[key] = row
    return joined


def load_revised(path):
    with research.connect(path) as db:
        db.execute("BEGIN")
        dataset = research.find_dataset(db, "TRUSTSE")
        dataset_id = dataset["DatasetID"]
        articles = snapshots.dataset_articles(db, dataset_id)
        fields = {row["name"] for row in db.execute("PRAGMA table_info(Articles)")}
        columns = ", ".join(key if key in fields else "NULL" for key in ("DOI", "Authors", "Venue"))
        extra = {key: (doi, authors, venue) for key, doi, authors, venue in db.execute(
            f"SELECT Key, {columns} FROM Articles WHERE DatasetID=?", (dataset_id,))}
        records = {}
        for key, row in articles.items():
            doi, authors, venue = extra[key]
            records[key] = Record(key, row.title, row.abstract, doi, row.bibtex, authors, None, venue, row.screening, row.final)
        membership = defaultdict(list)
        for sample, key in db.execute("""SELECT s.sample_id, m.article_id FROM jev_samples s
            JOIN jev_sample_articles m USING(sample_id) WHERE s.dataset_id=? ORDER BY s.sample_id, m.ordinal""",
                                      (dataset_id,)):
            membership[sample].append(key)
        attempts = defaultdict(set)
        for backend, key in db.execute("""SELECT DISTINCT e.backend, a.article_id FROM jev_attempts a
            JOIN jev_experiments e USING(experiment_id) JOIN jev_samples s USING(sample_id) WHERE s.dataset_id=?""",
                                       (dataset_id,)):
            attempts[key].add(backend)
        off_sample = attempts.keys() - set().union(*membership.values())
        if off_sample or not (set().union(*membership.values()) <= records.keys()):
            raise ValueError("A TRUSTSE development attempt or sample lies outside the revised records.")
        legacy = [dict(row) for row in db.execute("""SELECT LLMID AS model_id, ProjectID AS project_id, count(*) AS rows,
            count(DISTINCT L.ArticleKey) AS unique_articles, count(NULLIF(trim(L.Confidence),'')) AS confidence_rows,
            count(NULLIF(trim(L.RawOutput),'')) AS raw_output_rows
            FROM LLMDecisions L JOIN Articles A ON A.Key=L.ArticleKey
            WHERE A.DatasetID=? GROUP BY LLMID,ProjectID""", (dataset_id,))]
        legacy_ids = {row[0] for row in db.execute("SELECT DISTINCT ArticleKey FROM LLMDecisions")}
        rules = snapshots.eligibility("screening", True)
        snapshot = snapshots.capture(dataset, articles, rules, stage="unverified",
                                     source={"database": path.name, "scope": "revised SQLite TRUSTSE"})
    return records, membership, attempts, legacy, legacy_ids, snapshot, fields


def read_baseline(path):
    fields, rows = csv_rows(path)
    if set(fields) != {"Prompt", "Dataset", "Article", "Decision"}:
        raise ValueError("Expected the archived four-column GPT-4-Turbo outcome export.")
    results = {name: {} for name in PROMPTS}
    labels = defaultdict(set)
    for i, row in enumerate(rows, 2):
        prompt, article, code = row["Prompt"], row["Article"], row["Decision"]
        if row["Dataset"].casefold() != "trustse" or prompt not in results:
            continue
        if not article or article in results[prompt] or code not in OUTCOME:
            raise ValueError(f"Invalid or duplicate historical outcome on record {i}.")
        results[prompt][article] = (code, i)
        if code in GOLD:
            labels[article].add(GOLD[code])
    if not all(results.values()):
        raise ValueError("The historical export must contain nonempty TRUSTSE COT and SELECTION records.")
    return results, labels


def historical_confusion_matrices(path):
    _, rows = csv_rows(path)
    by_prompt = defaultdict(dict)
    for row in rows:
        if row["dataset"].casefold() == "trustse" and row["prompt"] in PROMPTS:
            outcome = row["llm_outcome"]
            cell = tuple(int(row[k]) for k in ("gold_include", "gold_exclude"))
            if outcome in by_prompt[row["prompt"]] or min(cell) < 0 or sum(cell) != int(row["total"]):
                raise ValueError("Invalid historical confusion matrix row.")
            by_prompt[row["prompt"]][outcome] = cell
    result = {}
    for prompt in PROMPTS:
        matrix = by_prompt[prompt]
        tp, fp = matrix["INCLUDE"]
        fn, tn = matrix["EXCLUDE"]
        u_pos, u_neg = map(sum, zip(matrix["MAYBE_INCLUDE"], matrix["MAYBE_EXCLUDE"]))
        counts = evaluation.Confusion(tp, tn, fp, fn, u_pos, u_neg)
        if matrix["TOTAL"] != (counts.positives, counts.negatives):
            raise ValueError(f"Aggregate totals differ from their cells for {prompt}.")
        result[prompt] = counts
    return result


def aggregate_metrics(path, outcomes, labels, original):
    matrices = historical_confusion_matrices(path)
    results = []
    observed_population = set().union(*outcomes.values())
    for prompt, articles in outcomes.items():
        counts = matrices[prompt]
        u_pos, u_neg = counts.uk_pos, counts.uk_neg
        observed = Counter(code for code, _ in articles.values())
        uk = {key for key, (code, _) in articles.items() if code == "UK"}
        uk_labels = Counter(original.get(key) or (next(iter(labels[key])) if len(labels.get(key, ())) == 1 else None)
                            for key in uk)
        available_mismatches = sum(key in original and code in GOLD and original[key] != GOLD[code]
                                   for key, (code, _) in articles.items())
        row = {"prompt": prompt, "historical_source": path.as_posix(),
               **counts.counts(), **evaluation.metrics(counts),
               **{f"csv_{code}": observed[code] for code in OUTCOME},
               "outcome_rows": len(articles), "outcome_id_coverage": len(articles) / len(observed_population),
               "collapsed_counts_match": all(counts.counts()[code] == observed[code] for code in OUTCOME),
               "uk_reference_include_available": uk_labels["INCLUDE"],
               "uk_reference_exclude_available": uk_labels["EXCLUDE"],
               "uk_reference_unresolved": uk_labels[None],
               "original_gold_overlap": len(original.keys() & articles.keys()),
               "original_gold_disagreements_on_definite_rows": available_mismatches,
               "full_uk_split_reconstructed": all(key in original for key in uk)
               and not available_mismatches and (u_pos, u_neg) == (uk_labels["INCLUDE"], uk_labels["EXCLUDE"])}
        results.append(row)
    return results


def inventory(name, path, records, fields, selected, *, status, equivalent=None):
    values = list(records.values())
    ids = [row.article_id for row in values if row.article_id]
    titles = [title_key(row.title) for row in values if title_key(row.title)]
    dois = [doi_key(row.doi) for row in values if doi_key(row.doi)]
    labels = Counter(row.label() for row in values)
    final = Counter(row.label("final") for row in values)
    return {"population": name, "source": str(path), "status": status, "rows": len(values),
            "unique_ids": len(set(ids)), "missing_ids": len(values) - len(ids), "duplicate_ids": len(ids) - len(set(ids)),
            "unique_content_records": len(corpus_key(records)), "include": labels["INCLUDE"], "exclude": labels["EXCLUDE"],
            "inclusion_prevalence": labels["INCLUDE"] / len(values) if values else None,
            "missing_reference": sum(not formatting(row.screening) for row in values),
            "unsupported_reference": sum(bool(formatting(row.screening)) and not row.label() for row in values),
            "final_include": final["INCLUDE"], "final_exclude": final["EXCLUDE"],
            "missing_final": sum(not formatting(row.final) for row in values),
            "unsupported_final": sum(bool(formatting(row.final)) and not row.label("final") for row in values),
            "raw_screening_final_agreement": sum(row.screening is not None and row.screening == row.final for row in values),
            "missing_titles": len(values) - len(titles), "missing_abstracts": sum(not formatting(row.abstract) for row in values),
            "duplicate_titles": len(titles) - len(set(titles)), "doi_rows": len(dois),
            "duplicate_dois": len(dois) - len(set(dois)), "suggested_eligible": sum(row.eligible for row in values),
            "eligible_include": sum(row.eligible and row.label() == "INCLUDE" for row in values),
            "eligible_exclude": sum(row.eligible and row.label() == "EXCLUDE" for row in values),
            **{f"with_{field}": sum(bool(formatting(getattr(row, field))) for row in values)
               for field in ("bibtex", "authors", "year", "venue")},
            "screening_column": selected["screening"], "final_column": selected["final"],
            "reference_stage": "unverified", "columns": " | ".join(sorted(fields)), "content_multiset_equals_revised": equivalent}


def mapping_artifacts(name, source, revised, dev, *, approximate=True):
    matches = align(source, revised, approximate=approximate)
    rows, content, references = [], [], []
    for hit in matches:
        old, new = source[hit.source], revised.get(hit.target)
        row = dict(comparison=name, source_key=hit.source, source_article_id=old.article_id,
                   revised_article_id=hit.target, status=hit.status, method=hit.method,
                   matching_value=hit.evidence, similarity=hit.score,
                   revised_complete_text=new.eligible if new else None,
                   revised_development=hit.target in dev if new else None)
        rows.append(row)
        if hit.status != "matched" or name == "historical_outcome_ids_to_revised":
            continue
        for field in CONTENT:
            first, second = getattr(old, field), getattr(new, field)
            status = field_difference(first, second, doi=field == "doi")
            if status != "exact":
                content.append(row | {"field": field, "difference": status, "source_value": first, "revised_value": second,
                                      "source_value_sha256": snapshots.fingerprint(first),
                                      "revised_value_sha256": snapshots.fingerprint(second)})
        for field in ("screening", "final"):
            a, b = getattr(old, field), getattr(new, field)
            if a != b:
                references.append(row | {"field": field, "source_raw": a, "revised_raw": b, "source_mapped": old.label(field),
                                         "revised_mapped": new.label(field), "mapped_changed": old.label(field) != new.label(field)})
    return rows, content, references


def populations(historical, revised, membership, attempts, original, mapping, curation, *, comparable, gold):
    eligible = {key for key, row in revised.items() if row.eligible}
    dev = set().union(*membership.values(), attempts)
    rows = []

    def add(name, ids, namespace, description, *, status="verified", include=None, exclude=None):
        rows.append(dict(population=name, count=len(ids) if ids is not None else None, identifier_namespace=namespace,
                         status=status, include=include, exclude=exclude, description=description,
                         membership=sorted(ids) if ids is not None else None))

    full = "historical export article IDs"
    add("historical_full", historical, full, "Union of the historical COT and SELECTION IDs. Gold totals are from aggregate matrices.",
        include=gold[0], exclude=gold[1])
    add("revised_full", revised, "SQLite", "Current imported records.", include=sum(r.label() == "INCLUDE" for r in revised.values()),
        exclude=sum(r.label() == "EXCLUDE" for r in revised.values()))
    add("revised_eligible", eligible, "SQLite", "Supported screening label and complete title and abstract.",
        include=sum(revised[k].label() == "INCLUDE" for k in eligible), exclude=sum(revised[k].label() == "EXCLUDE" for k in eligible))
    add("revised_development", dev, "SQLite", "Union of all persisted TRUSTSE sample members and recorded Jev attempts.")
    add("revised_eligible_outside_development", eligible - dev, "SQLite",
        "Complete-text records outside the known Jev development samples in the revised corpus.")
    for sample, ids in membership.items():
        add(sample, ids, "SQLite", "Persisted development sample membership.")
    if curation:
        curated_ids = {row.article_id for row in curation.values()}
        unique = None not in curated_ids and "" not in curated_ids and len(curated_ids) == len(curation)
        namespace = "public curation article IDs" if unique else "public curation source record numbers"
        keys = {i: row.article_id if unique else i for i, row in curation.items()}
        add("curation_release", keys.values(), namespace, "An additional source corpus, with its own keys.")
        eligible_curated = {keys[key] for key, row in curation.items() if row.eligible}
        add("curation_eligible_candidate", eligible_curated, namespace, "Possible historical cohort with unverified baseline linkage.",
            status="candidate", include=sum(row.eligible and row.label() == "INCLUDE" for row in curation.values()),
            exclude=sum(row.eligible and row.label() == "EXCLUDE" for row in curation.values()))
    resolved = {row["source_article_id"]: row["revised_article_id"] for row in mapping if row["status"] == "matched"
                and row["comparison"] in ("original_to_revised", "historical_outcome_ids_to_revised")
                and row["source_article_id"] in historical}
    ambiguous = {row["source_article_id"] for row in mapping if row["status"] == "ambiguous"
                 and row["comparison"] == "original_to_revised" and row["source_article_id"] in historical}
    dev_matches = {key for key, value in resolved.items() if value in dev}
    dev_dois = {doi_key(revised[key].doi) for key in dev} - {""}
    dev_titles = {title_key(revised[key].title) for key in dev} - {""}
    possible_dev = {row.article_id for row in original.values() if row.article_id in historical and
                    (doi_key(row.doi) in dev_dois or title_key(row.title) in dev_titles)}
    unknown = historical - resolved.keys()
    add("historical_verified_development_matches", dev_matches, full,
        "Verified matches to revised development. Unresolved identities may conceal more overlap.",
        status="verified_lower_bound")
    add("historical_unresolved_correspondence", unknown, full, "No verified counterpart in the revised corpus.")
    add("historical_ambiguous_candidates", ambiguous, full, "Original records with candidate matches requiring verification.")
    # Absence of a link cannot establish independent evaluation membership.
    original_ids = {row.article_id for row in original.values() if row.article_id}
    eligible_old = ({row.article_id for row in original.values() if row.eligible and row.article_id in historical}
                    if original_ids == historical and len(original) == len(historical) else None)
    add("historical_eligible", eligible_old, full, "Original complete-text eligibility requires original article records.",
        status="verified" if eligible_old is not None else "unverified")
    unseen = ((eligible_old & resolved.keys()) - dev_matches - possible_dev - ambiguous
              if eligible_old is not None and comparable else None)
    add("historical_verified_unseen_eligible", unseen, full,
        "Eligible historical records with established identity and no prior development use.",
        status="verified_subset" if unseen is not None else "unverified")
    return rows


def report(args):
    outcomes, labels = read_baseline(args.historical)
    historical = set().union(*outcomes.values())
    revised, members, attempts, legacy, legacy_ids, frozen, fields = load_revised(args.database)
    dev = set().union(*members.values(), attempts)
    revised_key = corpus_key(revised)
    aliases = {"screening": "Articles.ScreenedDecision", "final": "Articles.FinalDecision"}
    inv = [inventory("revised_sqlite", args.database, revised, fields, aliases, status="verified_revised", equivalent=True)]
    inputs = [args.historical, args.matrices, *args.revised_export]
    for path in args.revised_export:
        rows, cols, info = read_corpus(path)
        equivalent = corpus_key(rows) == revised_key
        inv.append(inventory("local_export", path, rows, cols, info,
                             status="verified_revised_copy" if equivalent else "unverified_export", equivalent=equivalent))
        if equivalent:
            revised = with_export_metadata(revised, rows)
    original, curation = {}, {}
    if args.original:
        records, cols, info = read_corpus(args.original)
        equivalent = corpus_key(records) == revised_key
        revised_copy = equivalent and {row.article_id for row in records.values()} != historical
        original = {} if revised_copy else records
        inv.append(inventory("original_candidate", args.original, records, cols, info,
                             status="revised_copy" if revised_copy else "candidate", equivalent=equivalent))
        inputs.append(args.original)
    else:
        inv.append({"population": "original_article_corpus", "status": "not_identified", "reference_stage": "unverified"})
    if args.curation:
        curation, cols, info = read_corpus(args.curation)
        inv.append(inventory("public_curation", args.curation, curation, cols, info, status="candidate_upstream_source",
                             equivalent=corpus_key(curation) == revised_key))
        inputs.append(args.curation)
    if args.curation_sent:
        sent, cols, info = read_corpus(args.curation_sent)
        inv.append(inventory("public_curation_sent", args.curation_sent, sent, cols, info,
                             status="candidate_upstream_source", equivalent=corpus_key(sent) == revised_key))
        inputs.append(args.curation_sent)
    else:
        sent = {}
    historical_sha = digest(args.historical.read_bytes())
    known = {k: next(iter(v)) for k, v in labels.items() if len(v) == 1}
    conflicts = {k for k, v in labels.items() if len(v) > 1}
    trusted_original_ids = Counter(row.article_id for row in original.values())
    original_gold = {row.article_id: row.label() for row in original.values()
                     if row.article_id in historical and trusted_original_ids[row.article_id] == 1 and row.label()}
    source_counts = Counter(original_gold.values())
    historical_metrics = aggregate_metrics(args.matrices, outcomes, labels, original_gold)
    row_labels = Counter(known.values())
    gold = {(row["N_positive"], row["N_negative"]) for row in historical_metrics}
    same_membership = all(ids.keys() == historical for ids in outcomes.values())
    comparable = len(original) == len(original_gold) == len(historical) and gold == {(source_counts["INCLUDE"], source_counts["EXCLUDE"])}
    comparable = comparable and same_membership and not conflicts and all(
        row["collapsed_counts_match"] and row["full_uk_split_reconstructed"] for row in historical_metrics)
    common_gold = next(iter(gold)) if len(gold) == 1 else (None, None)
    inv.append({"population": "historical_outcomes", "source": str(args.historical), "status": "outcome_ids_only",
                "rows": sum(map(len, outcomes.values())), "unique_ids": len(historical), "include": common_gold[0],
                "exclude": common_gold[1], "inclusion_prevalence": common_gold[0] / len(historical) if common_gold[0] is not None else None,
                "reference_stage": "unverified", "columns": "Prompt | Dataset | Article | Decision"})

    pairs = [("historical_outcome_ids_to_revised", {key: Record(key) for key in sorted(historical)})]
    if original:
        pairs.append(("original_to_revised", original))
    if curation:
        pairs.append(("public_curation_to_revised", curation))
    mapping, content, references = [], [], []
    for name, source in pairs:
        m, c, r = mapping_artifacts(name, source, revised, dev, approximate=name != pairs[0][0])
        mapping.extend(m)
        content.extend(c)
        references.extend(r)
    normalized = []
    for prompt, articles in outcomes.items():
        for key, (code, row_no) in sorted(articles.items()):
            normalized.append({"prompt": prompt, "dataset": "TRUSTSE", "historical_article_id": key,
                               "source_decision": code, "reported_operational_outcome": OUTCOME[code],
                               "reference_from_this_outcome": GOLD.get(code), "reference_from_either_outcome": known.get(key),
                               "reference_from_original_corpus": original_gold.get(key), "reference_conflict": key in conflicts,
                               "native_decision": None, "native_confidence": None, "source_file": str(args.historical),
                               "source_sha256": historical_sha, "source_record_number": row_no})
    pop = populations(historical, revised, members, attempts, original, mapping, curation, comparable=comparable,
                      gold=common_gold)
    development = []
    for key in sorted(dev):
        peers = [row for row in mapping if row["revised_article_id"] == key]
        for row in peers or [{}]:
            development.append({"revised_article_id": key, "sample_ids": " | ".join(s for s, ids in members.items() if key in ids),
                                "attempt_backends": " | ".join(sorted(attempts.get(key, ()))), "comparison": row.get("comparison"),
                                "source_article_id": row.get("source_article_id"), "status": row.get("status", "unlinked"),
                                "method": row.get("method")})
    accepted = {(row["comparison"], row["revised_article_id"]) for row in mapping if row["status"] == "matched"}
    proposed = {(row["comparison"], row["revised_article_id"]) for row in mapping if row["status"] == "ambiguous"
                and row["revised_article_id"]}
    unresolved = [row for row in mapping if row["status"] != "matched"]
    for name, _ in pairs:
        for key in sorted(revised):
            if (name, key) not in accepted:
                unresolved.append(dict(comparison=name, revised_article_id=key, method="reverse_coverage",
                                       status=("ambiguous_target" if (name, key) in proposed else "unlinked_target"),
                                       revised_complete_text=revised[key].eligible, revised_development=key in dev))
    return {"inputs": inputs, "inventory": inv, "mapping": mapping, "content": content, "references": references,
            "unresolved": unresolved, "development": development, "populations": pop, "historical_metrics": historical_metrics,
            "normalized": normalized, "historical": historical, "same_membership": same_membership, "common_gold": common_gold,
            "label_conflicts": conflicts, "encoded_references": row_labels, "comparable": comparable, "legacy": legacy,
            "legacy_overlap": len(historical & legacy_ids), "frozen": frozen, "original": original,
            "curation": curation,
            "curation_same_as_sent": bool(sent and curation) and corpus_key(sent) == corpus_key(curation)}


def table(rows, fields=()):
    columns = tuple(dict.fromkeys((*fields, *(key for row in rows for key in row))))
    return csv_bytes(columns, ([row.get(key) for key in columns] for row in rows))


def write_report(args, audit):
    from scripts.trustse_alignment_reports import narrative

    def json_bytes(value):
        return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")

    population_rows = [{key: value for key, value in row.items() if key != "membership"} for row in audit["populations"]]
    files = {
        "dataset-inventory.csv": table(audit["inventory"]),
        "original-revised-article-mapping.csv": table(audit["mapping"], MAP_FIELDS),
        "unmatched-and-ambiguous-articles.csv": table(audit["unresolved"], MAP_FIELDS),
        "article-content-differences.csv": table(audit["content"], (*MAP_FIELDS, "field", "difference", "source_value",
                                                                 "revised_value", "source_value_sha256", "revised_value_sha256")),
        "reference-label-differences.csv": table(audit["references"], (*MAP_FIELDS, "field", "source_raw", "revised_raw",
                                                                     "source_mapped", "revised_mapped", "mapped_changed")),
        "development-data-overlap.csv": table(audit["development"]),
        "evaluation-populations.csv": table(population_rows),
        "evaluation-populations.json": json_bytes(audit["populations"]),
        "historical-gpt4-metrics.csv": table(audit["historical_metrics"]),
        "normalized-historical-predictions.csv": table(audit["normalized"]),
        "revised-reference-snapshot.json": json_bytes(audit["frozen"].document()),
    }
    curated = {r.article_id: snapshots.Article(r.article_id, r.title, r.abstract, r.bibtex, r.screening, r.final)
               for r in audit["curation"].values() if r.article_id}
    curation_snapshot = None
    if curated and len(curated) == len(audit["curation"]):
        curation_snapshot = snapshots.capture(
            {"DatasetID": "trustse-public-curation", "Name": "TRUSTSE"}, curated,
            snapshots.eligibility("screening", True), stage="unverified",
            source={"scope": "candidate_upstream_corpus", "source_file": str(args.curation),
                    "source_file_sha256": digest(args.curation.read_bytes())})
        files["curation-reference-snapshot.json"] = json_bytes(curation_snapshot.document())
    if audit["original"]:
        source = audit["original"]
        sources = [{
            "record_key": key, **asdict(row), "screening_mapped": row.label(), "final_mapped": row.label("final"),
            "content_sha256": snapshots.fingerprint({field: getattr(row, field) for field in CONTENT}),
        } for key, row in source.items()]
        snapshot = {"version": 1, "reference_stage": "unverified", "reference_basis": "screening",
                    "eligibility": snapshots.eligibility("screening", True),
                    "dataset_sha256": snapshots.fingerprint(sorted(
                        (snapshots.fingerprint(asdict(row)) for row in source.values()))),
                    "records": sources, "source_path": str(args.original), "created_utc": audit["frozen"].created_utc}
        files["original-reference-snapshot.json"] = json_bytes(snapshot | {"snapshot_sha256": snapshots.fingerprint(snapshot)})
    if args.context:
        context = json.loads(args.context.read_bytes())
    else:
        context = {}
    files.update({name: text.encode("utf-8") for name, text in narrative(audit, context).items()})
    source_paths = [*audit["inputs"], *(p for p in (args.context,) if p)]
    manifest = {"version": 1, "historical_stage": "unverified", "original_membership_verification": audit["comparable"],
                "original_snapshot": "original-reference-snapshot.json" if audit["original"] else None,
                "original_status": "captured_unverified_stage" if audit["original"] else "original_530_corpus_unavailable",
                "revised_dataset_sha256": audit["frozen"].dataset_sha256,
                "revised_reference_snapshot_sha256": audit["frozen"].sha256,
                "candidate_curation_dataset_sha256": curation_snapshot.dataset_sha256 if curation_snapshot else None,
                "historical_membership_sha256": snapshots.fingerprint(sorted(audit["historical"])),
                "historical_outcomes_sha256": snapshots.fingerprint(
                    sorted((r["prompt"], r["historical_article_id"], r["source_decision"]) for r in audit["normalized"])),
                "mapping_sha256": snapshots.fingerprint(audit["mapping"]),
                "development_membership_sha256": snapshots.fingerprint(
                    next(r["membership"] for r in audit["populations"] if r["population"] == "revised_development")),
                "eligibility": snapshots.eligibility("screening", True),
                "input_sha256": {p.as_posix(): digest(p.read_bytes()) for p in dict.fromkeys(source_paths)},
                "output_sha256": {name: digest(data) for name, data in files.items()},
                "created_utc": audit["frozen"].created_utc}
    files["reference-snapshot-manifest.json"] = json_bytes(manifest)
    with new_artifacts({args.output / name: data for name, data in files.items()}, directory=args.output):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=DATA / "results.sqlite")
    parser.add_argument("--historical", type=Path, default=DATA / "final_gpt4_data_parsed_2-30740.csv")
    parser.add_argument("--matrices", type=Path, default=DATA / "reference/trustse-historical/confusion-matrices.csv")
    parser.add_argument("--revised-export", action="append", type=Path,
                        help="Revised corpus export. Defaults to data/trustse.csv. Repeat to audit additional copies.")
    parser.add_argument("--original", type=Path, help="candidate with article text, stable IDs, and stored reference labels")
    parser.add_argument("--curation", type=Path, help="distinct upstream curation TSV")
    parser.add_argument("--curation-sent", type=Path, help="alternate export of the upstream curation TSV")
    parser.add_argument("--context", type=Path, help="provenance notes and hashes for inspected source documents")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args(argv)
    if args.revised_export is None:
        args.revised_export = [DATA / "trustse.csv"]
    if args.output.exists():
        parser.error("Choose a fresh output directory.")
    write_report(args, report(args))
    print(f"Wrote the offline TRUSTSE alignment audit to {args.output}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
