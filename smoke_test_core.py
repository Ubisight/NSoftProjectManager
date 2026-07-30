from __future__ import annotations

import tempfile
from datetime import datetime

from nsoft_project_manager.storage import (
    ConflictError,
    CsvRepository,
    join_ids,
    parse_timestamp,
    split_ids,
)


def test_split_and_join_ids() -> None:
    assert split_ids("") == []
    assert split_ids("   ") == []
    assert split_ids("EMP-1") == ["EMP-1"]
    assert split_ids(" EMP-1 , EMP-2 ,, ") == ["EMP-1", "EMP-2"]
    assert join_ids([]) == ""
    assert join_ids(["EMP-1", "EMP-2"]) == "EMP-1,EMP-2"
    assert join_ids([" EMP-1 ", "EMP-1", "", "EMP-2"]) == "EMP-1,EMP-2"


def test_parse_timestamp() -> None:
    assert parse_timestamp("") is None
    assert parse_timestamp("pas une date") is None
    assert parse_timestamp("2026-07-30 14:32:10") == datetime(2026, 7, 30, 14, 32, 10)
    assert parse_timestamp("2026-07-30 14:32") == datetime(2026, 7, 30, 14, 32)


def test_conflict_detection() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_core_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()

        project = repository.upsert_project({"name": "Projet A"}, "Marie")
        current_stamp = repository.read_updated_at("project", project["project_id"])
        assert current_stamp == project["updated_at"]

        updated = repository.upsert_project(
            {"project_id": project["project_id"], "name": "Projet A2"},
            "Marie",
            expected_updated_at=current_stamp,
        )
        assert updated["name"] == "Projet A2"

        # Horodatage volontairement perime: now_iso a la seconde pres, comparer deux
        # ecritures consecutives rendrait le test intermittent.
        try:
            repository.upsert_project(
                {"project_id": project["project_id"], "name": "Projet A3"},
                "Luc",
                expected_updated_at="2020-01-01 00:00:00",
            )
        except ConflictError:
            pass
        else:
            raise AssertionError("ConflictError attendue sur un updated_at perime")

        rows = repository.list_projects()
        assert len(rows) == 1
        assert rows[0]["name"] == "Projet A2"

        assert repository.read_updated_at("project", project["project_id"]) == updated["updated_at"]
        assert repository.read_updated_at("project", "PRJ-INCONNU") is None


def test_creation_ignores_expected_updated_at() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_core_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        created = repository.upsert_task(
            {"title": "Petit boulot", "project_id": "PRJ-1"},
            "Marie",
            expected_updated_at="2020-01-01 00:00:00",
        )
        assert created["task_id"]


def run() -> None:
    test_split_and_join_ids()
    test_parse_timestamp()
    test_conflict_detection()
    test_creation_ignores_expected_updated_at()


if __name__ == "__main__":
    run()
    print("Core smoke test: OK")
