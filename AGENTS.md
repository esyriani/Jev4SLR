# Jev Screening Experiments

- Follow the active scope in docs/roadmap.md. Keep the Python 3.10+ CLI standalone, separate from ReLiS and the PromptSR reference code.
- Use the OpenRouter Decisions API with explicitly versioned TypeSafe Jev models. Default to typesafe/jev-1.14. Keep credentials in environment variables and out of logs and artifacts. Mark MockJev evidence by backend.
- Keep request construction, transport, and persistence separate. Send only article text and screening instructions to Jev. Keep human decisions and prior predictions local.
- Preserve native outputs, raw API evidence, protocol text, and experiment provenance. Protect existing artifacts and resume only when the effective inputs match.
- Keep src/jev_screening/schema.sql as the final Jev schema. Initialize a research snapshot that has no Jev tables. Reject incompatible schema shapes. Omit migration chains, schema version trackers, and compatibility patches.
- Reuse shared parsers, validators, and writers where their behavior matches. Remove unused implementations and obsolete documentation as part of a refactor. Keep dependencies minimal.
- Keep documentation concise and runnable. Record decisions affecting research methodology, and obtain researcher approval for substantive changes beyond the active scope.
- Use focused tests for external contracts, evidence integrity, retries, and resumption. Cover distinct failure modes and run existing tests when behavior changes. Keep automated tests offline with mocked HTTP.
- Execute live smoke tests and large-scale experiments only with explicit authorization. Keep credentials, private datasets, and experimental results out of Git.
