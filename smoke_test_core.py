from __future__ import annotations

import tempfile
from datetime import datetime, timedelta

from nsoft_project_manager.editlock import EditLock, LockState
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


def test_lock_acquire_and_release() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        luc = EditLock(folder, "Luc", host_name="PC-LUC")

        assert marie.read_state().is_free is True
        assert marie.holds_lock() is False

        assert marie.acquire("auto") is True
        assert marie.holds_lock() is True

        state = luc.read_state()
        assert state.is_free is False
        assert state.holder_user == "Marie"
        assert state.holder_host == "PC-MARIE"
        assert state.holder_label() == "Marie (PC-MARIE)"
        assert luc.acquire("auto") is False
        assert luc.holds_lock() is False

        marie.release()
        assert marie.holds_lock() is False
        assert luc.read_state().is_free is True
        assert luc.acquire("manuel") is True
        assert luc.read_state().mode == "manuel"


def test_lock_takeover_when_stale() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        luc = EditLock(folder, "Luc", host_name="PC-LUC")

        marie.acquire("manuel")
        state = luc.read_state()
        assert state.is_stale() is False
        assert state.is_stale(datetime.now() + timedelta(seconds=400)) is True

        assert luc.acquire("auto") is False
        assert luc.acquire("auto", force=True) is True
        assert luc.holds_lock() is True
        # Marie a perdu la main sans le savoir : son claim_id ne correspond plus.
        assert marie.holds_lock() is False


def test_lock_requests() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        luc = EditLock(folder, "Luc", host_name="PC-LUC")

        marie.acquire("manuel")
        luc.request()
        luc.request()

        state = marie.beat()
        assert state.pending_requests("Marie", "PC-MARIE") == ["Luc (PC-LUC)"]
        assert state.holder_user == "Marie"

        marie.release()
        assert marie.read_state().is_free is True


def test_lock_reacquire_preserves_requests() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        luc = EditLock(folder, "Luc", host_name="PC-LUC")

        marie.acquire("manuel")
        luc.request()
        assert marie.read_state().pending_requests("Marie", "PC-MARIE") == ["Luc (PC-LUC)"]

        # Marie re-acquiert (meme detenteur) : la demande en attente doit survivre.
        assert marie.acquire("manuel") is True
        assert marie.read_state().pending_requests("Marie", "PC-MARIE") == ["Luc (PC-LUC)"]

        marie.release()

        # Une vraie prise de controle (verrou libre) doit repartir d'une file vide.
        assert luc.acquire("auto") is True
        assert luc.read_state().pending_requests("Luc", "PC-LUC") == []


def test_lock_heartbeat_refreshes() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        marie.acquire("manuel")
        first = marie.read_state().heartbeat
        assert first
        state = marie.beat()
        assert state.heartbeat >= first


def test_lock_state_defaults() -> None:
    empty = LockState()
    assert empty.is_free is True
    assert empty.is_stale() is False
    assert empty.holder_label() == ""


def run() -> None:
    test_split_and_join_ids()
    test_parse_timestamp()
    test_conflict_detection()
    test_creation_ignores_expected_updated_at()
    test_lock_acquire_and_release()
    test_lock_takeover_when_stale()
    test_lock_requests()
    test_lock_reacquire_preserves_requests()
    test_lock_heartbeat_refreshes()
    test_lock_state_defaults()


if __name__ == "__main__":
    run()
    print("Core smoke test: OK")
