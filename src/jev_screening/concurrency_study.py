"""Dataset-independent randomization and execution evidence checks."""

import json
import random
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import TypedDict


class StudyRun(TypedDict):
    experiment_id: str
    parent_experiment: str
    block: int
    block_position: int
    concurrency: int
    repetition: int


def randomized_schedule(parents: Iterable[str], levels: Sequence[int], blocks: int, seed: int,
                        *, tag: str = "") -> list[StudyRun]:
    combinations = [(parent, level) for parent in parents for level in levels]
    rng = random.Random(seed)
    rows = []
    for block in range(1, blocks + 1):
        cells = combinations.copy()
        rng.shuffle(cells)
        for position, (parent, level) in enumerate(cells, 1):
            prefix = f"{parent}-{tag}" if tag else parent
            rows.append(StudyRun(experiment_id=f"{prefix}-C{level:02d}-R{block:02d}", parent_experiment=parent,
                                 block=block, block_position=position, concurrency=level, repetition=block))
    return rows


def read_execution_evidence(path: Path, runs: list[dict], *, backend: str) -> list[dict]:
    if not path.exists():
        return []
    names = {row["experiment_id"]: row for row in runs}
    seen = []
    with path.open(encoding="utf-8") as file:
        for line in file:
            row = json.loads(line)
            if (name := row["experiment_id"]) not in names:
                continue
            design = names[name]
            if (row["configured_concurrency"] != design["concurrency"] or row["backend"] != backend
                    or row["experiment_input_sha256"] != design["experiment_input_sha256"]
                    or (row.get("actual_maximum_in_flight") or 0) > design["concurrency"]):
                raise ValueError(f"Execution settings or measurements do not match the frozen plan for {name}.")
            seen.append(row)
    starts = list(dict.fromkeys(row["experiment_id"] for row in seen if row["event"] == "session_started"))
    if starts != list(names)[:len(starts)]:
        raise ValueError("Execution order differs from the randomized block schedule.")
    return seen
