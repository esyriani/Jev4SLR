# Architecture

- **Research data** reads the PromptSR SQLite snapshot and shares dataset lookup and human-label mapping across the sampler and reference exporter. Article CSVs and reference CSVs have separate schemas.
- **Screening** builds Decisions payloads from the title, abstract, and protocol. It validates native Noul and Choice answers and derives the binary threshold decision.
- **Execution** selects OpenRouter or MockJev and passes both through the same HTTP response parser. One outcome representation supplies response metadata, prediction fields, and error status to both output paths.
- **Storage** writes exclusive CSV and JSON bundles. A failed multi-file write removes the files created by that write.
- **Experiments** use the five tables in [schema.sql](../src/jev_screening/schema.sql). One coordinator owns the SQLite writes. It commits attempts for available slots before submitting them to the worker pool, and commits outcomes already available when the pool returns. The runner checks the plan fingerprint on resume. Status and export use the accepted success for each article, with the latest attempt as a status fallback.
- **Evaluation** reads a consistent SQLite snapshot and reuses experiment and reference lookups. Pure policy and metric functions evaluate Noul, binary Choice, and four-way Choice. CSV reports preserve native evidence, abstention reasons, and the exact human labels and their fingerprint.

The SQLite research tables and the Jev schema coexist. The schema is applied only when the database has no Jev objects. Experiment planning reads article text and the registered prompt. Reference labels are accessed during sample preparation or export.

The configured concurrency bounds the combined number of submitted, executing, and completed but uncommitted attempts. Workers perform the HTTP exchange and validate the response. The coordinator takes the first available completion and collects other finished futures without waiting for them. A failed write rolls back its transaction. Resume skips accepted records and recovers durable running attempts within their individual budgets. The execution log measures worker scheduling, HTTP overlap, coordinator waiting, and SQLite operation and commit times separately.
