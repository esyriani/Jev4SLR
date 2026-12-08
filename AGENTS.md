# Jev Screening Experiments

- Follow the active scope in docs/roadmap.md. Keep the Python 3.10+ CLI standalone, separate from ReLiS and the PromptSR reference code.
- Use the OpenRouter Decisions API with explicitly versioned TypeSafe Jev models. Default to typesafe/jev-1.14. Keep credentials in environment variables and out of logs and artifacts. Mark MockJev evidence by backend.
- Use Jev-Binary and Jev-FourWay for the frozen configurations in code, documentation, and results. Use study or cohort suffixes to identify individual executions.
- Keep request construction, transport, and persistence separate. Send only article text and screening instructions to Jev. Keep human decisions and prior predictions local.
- Preserve native outputs, raw API evidence, protocol text, and experiment provenance. Protect existing artifacts and resume only when the effective inputs match.
- Keep src/jev_screening/schema.sql as the final Jev schema. Initialize a research snapshot that has no Jev tables. Reject incompatible schema shapes. Omit migration chains, schema version trackers, and compatibility patches.
- Reuse shared parsers, validators, and writers where their behavior matches. Remove unused implementations and obsolete documentation as part of a refactor. Keep dependencies minimal.
- Keep documentation concise and runnable. Record decisions affecting research methodology, and obtain researcher approval for substantive changes beyond the active scope.
- Use MockJev for screening in automated tests. Use synthetic responses or mocked HTTP for transport error cases. Never call the real Jev API or use live credentials during tests. Keep authorized live experiments separate from the test suite.
- Use focused tests for external contracts, evidence integrity, retries, and resumption. Cover distinct failure modes and run the full suite when behavior changes.
- Execute live smoke tests and large-scale experiments only with explicit authorization. Version the reviewed aggregate benchmark under `benchmark/` and synthetic examples under `examples/`. Keep credentials, source articles and labels, article-level predictions, raw API evidence, databases, and intermediate outputs out of Git.
