# TRUSTSE COT–SELECTION source audit

## Source verification

The supplied [original COT prompt](../data/trustse_COT.txt) is recorded in SQLite with SHA-256 `119455974213d1745373c6e3ce576c75d4587f81c523545d78167babd4ba1ec4`. The researcher supplied the [original TRUSTSE SELECTION prompt](../data/trustse_SELECTION.txt) on December 7, 2026. The archive preserves the contents of the supplied code block as UTF-8 with LF line endings and a final newline. Its SHA-256 is `2d109e2595734fc2a2b224fdec2a60f5ed71a620e6653032aa9e31b9f8649cbb`.

The historical GPT-4 export contains 530 TRUSTSE decisions under SELECTION and 530 under COT. The columns are `Prompt`, `Dataset`, `Article`, and `Decision`. The TRUSTSE rows match the manuscript's replication export. The researcher's supplied text establishes the prompt source for Increment 6B. The CSV provides no historical request bodies or prompt hashes to independently verify the bytes sent to GPT-4.

The study manuscript's SELECTION excerpt illustrates the DSL-composition review. The TRUSTSE study metadata workbook lists definitions, questions, and eligibility criteria, but does not establish which wording or decision logic the historical model received. The available thesis-era database dumps contain rendered prompts for other reviews and have zero article-ID matches with the historical TRUSTSE export.

The public SRBench package has a TRUSTSE example configuration for the random baseline and a template with an ANY-exclusion rule. Its example excludes studies without full-text access or peer review and omits the blanket secondary-study ban in the supplied COT prompt. It belongs to a different experiment. The earlier five-review ChatGPT replication package contains prompts for its five datasets and has no TRUSTSE prompt. [SRBench replication package](https://zenodo.org/records/20434525) · [Earlier ChatGPT replication package](https://zenodo.org/records/10257742)

## Original prompt components

| Component | Supplied original COT | Supplied original SELECTION | Equivalence |
| --- | --- | --- | --- |
| Persona | Expert conducting a review of trust in the worldwide software ecosystem | Same opening wording | Identical |
| Task formulation | Decide inclusion or exclusion from the SLR using title and abstract | Decide retention for full-text screening or exclusion at title and abstract screening | SELECTION names the screening stage |
| Domain description | Defines ecosystems, actors, and trustworthiness using software security failures and asks for exclusive topic focus | Same opening wording | Identical |
| Research questions | Definitions of software and ecosystem trust and factors used to select products, versions, managers, organizations, and engineers | Same two questions as a numbered list | Same content |
| Inclusion criteria | Checks software engineering, publication since 1990, and whether the article helps answer the questions | Checks the same questions and expresses the domain and year checks as exclusions | Same substantive criteria |
| Exclusion criteria | Checks language, completeness, length, and publication format | Lists the same four checks as explicit exclusions | Same substantive criteria |
| Study-type restrictions | Excludes informal literature and secondary or tertiary studies | Explicitly lists both exclusions | Same substantive criteria |
| Logical conditions | Orders topic, questions, study type, and decision | Requires exclusion when any of eight listed conditions is true | SELECTION makes the ANY rule explicit |
| Leniency | Favors mistaken inclusion over mistaken exclusion | Same wording | Identical |
| Uncertainty instructions | Gives a leniency preference for close calls | Gives the same leniency preference | The supplied texts leave missing information and uncertainty categories unspecified |
| Confidence instructions | No self-reported confidence instruction | No self-reported confidence instruction | Same |
| Final decision question | Asks about inclusion in the SLR | Asks about retention for full-text screening | SELECTION names the decision stage, as does the E02 adaptation |
| Output format | Ends with the decision question | Ends with the decision question | Neither supplied artifact specifies serialization |

Both prompts use the same substantive screening criteria, including the exclusion of secondary and tertiary studies. The 6B comparison evaluates whole prompt configurations. SELECTION changes the presentation, makes the ANY rule explicit, and names the screening stage in its original wording. The explicit rule applies when evidence establishes an exclusion criterion. The E03-MAYBE definitions reserve both MAYBE outcomes for insufficient evidence and retain those articles for further assessment, so they can coexist with the original SELECTION rule. The [TRUSTSE provenance audit](trustse-provenance-audit.md) documents the secondary-study restriction and the unresolved stage represented by the stored reference labels.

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

1. Archived and fingerprinted the researcher-supplied SELECTION source and completed the component comparison above.
2. Adapt the input and final response instructions, preserve the criteria and decision logic, and register the two variants. Verify the diffs and fingerprint the four dry runs before execution.
3. Use the existing sequential runner and strict prompt-comparison mode. Reuse the Increment 6A operating-point analysis for D1, D2, and pooled development evidence, including exact exclusion-set comparisons with prior COT configurations.
