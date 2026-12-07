# TRUSTSE COT–SELECTION source audit

## Source verification

The supplied [original COT prompt](../data/trustse_COT.txt) is recorded in SQLite with SHA-256 `119455974213d1745373c6e3ce576c75d4587f81c523545d78167babd4ba1ec4`. The exact historical TRUSTSE SELECTION prompt is still needed. The historical GPT-4 export contains 530 TRUSTSE decisions under SELECTION and 530 under COT. Its fields are `Prompt`, `Dataset`, `Article`, and `Decision`. These TRUSTSE rows match the manuscript’s replication export exactly.

The study manuscript's SELECTION excerpt illustrates the DSL-composition review. The TRUSTSE study metadata workbook lists definitions, questions, and eligibility criteria, but does not establish which wording or decision logic the historical model received. The available thesis-era database dumps contain rendered prompts for other reviews and have zero article-ID matches with the historical TRUSTSE export.

The public SRBench package has a TRUSTSE example configuration for the random baseline and a template with an ANY-exclusion rule. Its example excludes studies without full-text access or peer review and omits the blanket secondary-study ban in the supplied COT prompt. It belongs to a different experiment. The earlier five-review ChatGPT replication package contains prompts for its five datasets and has no TRUSTSE prompt. [SRBench replication package](https://zenodo.org/records/20434525) · [Earlier ChatGPT replication package](https://zenodo.org/records/10257742)

## Original prompt components

| Component | Supplied original COT | Historical TRUSTSE SELECTION |
| --- | --- | --- |
| Persona | Expert conducting a review of trust in the worldwide software ecosystem | Awaiting exact text |
| Task formulation | Decide inclusion or exclusion using title and abstract | Awaiting exact text |
| Domain description | Defines ecosystems, actors, and trustworthiness using software security failures. Asks for exclusive topic focus. | Awaiting exact text |
| Research questions | Asks how software and ecosystem trust are defined and what factors end-user organizations consider when selecting software products, versions, managers, organizations, and engineers | Awaiting exact text |
| Inclusion criteria | Checks software engineering, publication since 1990, and whether the study helps answer the questions | Awaiting exact text |
| Exclusion criteria | Checks language, completeness, length, and publication format. The supplied text has no explicit full-text access or peer-review criterion. | Awaiting exact text |
| Study-type restrictions | Explicitly excludes informal literature and secondary or tertiary studies | Awaiting exact text |
| Logical conditions | Procedural sequence for topic, questions, study type, and decision. No explicit ANY/ALL rule. | Awaiting exact text |
| Leniency | Favors mistaken inclusion over mistaken exclusion | Awaiting exact text |
| Uncertainty instructions | Leniency is the only explicit guidance for close calls. No missing-information rule or uncertainty label. | Awaiting exact text |
| Confidence instructions | The supplied file contains no self-reported confidence instruction | Awaiting exact text |
| Final decision question | Asks whether the article should be included in the SLR | Awaiting exact text |
| Output format | The supplied file ends with the decision question and specifies no serialization | Awaiting exact text |

Protocol equivalence, the original logical conditions, and compatibility with separate MAYBE outcomes remain open until the source is available. The [TRUSTSE provenance audit](trustse-provenance-audit.md) documents the original COT’s secondary-study restriction and the unresolved stage represented by the stored reference labels.

## Verified comparators

| Comparison baseline | Registered protocol | Adapted SHA-256 |
| --- | --- | --- |
| E02 and E02-D2 | [COT for binary Choice](../data/trustse_COT_jev.txt) | `517dce61e7b69a978f4ee7aa2d636756d53e8539706f020d45effd3be82d05ec` |
| E03-MAYBE and E03-MAYBE-D2 | [COT for four-way Choice](../data/trustse_COT_jev_four_way.txt) | `ce7727907d7de1ec4a2adde6435d37495e144275188eaecbbcba80da7cbbb3c1` |

The four primary comparator runs are complete on `typesafe/jev-1.14-20261014`. Each accepted payload has one title, one abstract, and one screening question. Binary native order is INCLUDE, EXCLUDE. Four-way native order is INCLUDE, EXCLUDE, MAYBE_INCLUDE, MAYBE_EXCLUDE. The same order and definitions apply on both samples. The definitions come from the accepted request evidence and match [the standard Choice criteria](../src/jev_screening/screening.py).

| Development sample | Members | Stored INCLUDE / EXCLUDE | Sample CSV SHA-256 |
| --- | ---: | ---: | --- |
| D1, seed 42 | 30 | 15 / 15 | `88cbebe1b2dbf74b05067469306aea682ac7966454da008c91131f9face699f6` |
| D2, seed 43 | 30 | 15 / 15 | `ca0aa63d433be191be6fa38e21e4a0131308fdab7d39b6c550083bd4a3b25e9c` |

## Implementation sequence

1. Identify and fingerprint the exact historical SELECTION source. Complete the component comparison and consult the researcher if its logical conditions conflict with the four-way outcome definitions.
2. Adapt the input and final response instructions, preserve the criteria and decision logic, and register the two variants. Verify the diffs and fingerprint the four dry runs before execution.
3. Use the existing sequential runner and strict prompt-comparison mode. Reuse the Increment 6A operating-point analysis for D1, D2, and pooled development evidence, including exact exclusion-set comparisons with prior COT configurations.
