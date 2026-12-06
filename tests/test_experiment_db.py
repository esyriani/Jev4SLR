import pytest

from jev_screening.experiment_db import open_database
from jev_screening.research import connect


def test_initializes_one_schema_without_changing_research_tables(research_database):
    with connect(research_database, writable=True) as db:
        db.execute("INSERT INTO Dataset VALUES ('D1', 'research')")

    with open_database(research_database) as db:
        names = {row[0] for row in db.execute("SELECT name FROM sqlite_schema WHERE type = 'table'")}
        assert names == {"Dataset", "Articles", "jev_samples", "jev_sample_articles", "jev_prompts",
                         "jev_experiments", "jev_attempts"}
        assert [tuple(row) for row in db.execute("SELECT * FROM Dataset")] == [("D1", "research")]
    before = research_database.read_bytes()
    with open_database(research_database):
        pass
    assert research_database.read_bytes() == before


def test_rejects_incompatible_schema_without_modifying_it(research_database):
    with connect(research_database, writable=True) as db:
        db.execute("CREATE TABLE jev_samples (sample_id TEXT PRIMARY KEY)")
    before = research_database.read_bytes()

    with pytest.raises(ValueError, match="does not have the current Jev schema"):
        with open_database(research_database):
            pytest.fail("Incompatible schema was accepted")

    assert research_database.read_bytes() == before
