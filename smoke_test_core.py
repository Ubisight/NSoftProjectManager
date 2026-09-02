from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from nsoft_project_manager.editlock import EditLock, LockState
from nsoft_project_manager.freshness import FreshnessState, evaluate_freshness
from nsoft_project_manager.writeguard import WriteGuard
from nsoft_project_manager.protoncli import CliOutcome, ProtonCli, node_name
from nsoft_project_manager.protonlock import (
    LockResult,
    ProtonLockManager,
    Stamp,
    parse_stamp,
)
from nsoft_project_manager.storage import (
    ConflictError,
    CsvRepository,
    MetaUnavailableError,
    file_sha256,
    join_ids,
    parse_app_version,
    parse_timestamp,
    split_ids,
)


def _fake_runner(responses: list[tuple[int, str, str]]):
    """Lanceur injectable : rend les reponses dans l'ordre, et note les appels."""
    calls: list[list[str]] = []

    def runner(args: list[str], timeout_seconds: float) -> tuple[int, str, str]:
        calls.append(list(args))
        if not responses:
            raise AssertionError("appel CLI inattendu")
        return responses.pop(0)

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


def test_cli_success_parses_nodes() -> None:
    payload = '[{"name":{"ok":true,"value":"edition"},"type":"folder",'
    payload += '"nameAuthor":{"ok":true,"value":"a@b.c"},'
    payload += '"creationTime":"2026-09-02T15:59:04.000Z"}]'
    runner = _fake_runner([(0, payload, "")])
    cli = ProtonCli("proton-drive.exe", runner=runner)
    result = cli.list_nodes("/my-files/.nsoft-locks")
    assert result.outcome is CliOutcome.OK
    assert result.ok is True
    nodes = result.nodes()
    assert len(nodes) == 1
    assert node_name(nodes[0]) == "edition"
    # Les arguments partent en liste, jamais via un shell, et --json est ajoute.
    assert runner.calls[0][1:] == [
        "filesystem",
        "list",
        "/my-files/.nsoft-locks",
        "--json",
    ]


def test_cli_failure_is_not_parsed_as_text() -> None:
    runner = _fake_runner([(1, "", "A file or folder with that name already exists")])
    cli = ProtonCli("proton-drive.exe", runner=runner)
    result = cli.create_folder("/my-files/.nsoft-locks", "edition")
    assert result.outcome is CliOutcome.FAILED
    assert result.ok is False
    assert result.exit_code == 1
    # Le texte est conserve pour le journal, mais aucune decision ne s'y appuie.
    assert result.nodes() == []


def test_cli_unavailable_when_runner_raises() -> None:
    def runner(args: list[str], timeout_seconds: float):
        raise OSError("introuvable")

    cli = ProtonCli("proton-drive.exe", runner=runner)
    result = cli.list_nodes("/my-files")
    assert result.outcome is CliOutcome.UNAVAILABLE
    assert result.ok is False


def test_cli_empty_listing_is_ok() -> None:
    runner = _fake_runner([(0, "", "")])
    cli = ProtonCli("proton-drive.exe", runner=runner)
    result = cli.list_nodes("/my-files/.nsoft-locks")
    assert result.ok is True
    assert result.nodes() == []


def test_stamp_write_records_generation_and_hashes() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_stamp_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        assert repository.local_generation() == (0, "")

        repository.stamp_write("abc123", 4)
        assert repository.local_generation() == (4, "abc123")
        assert repository.hashes_match() is True

        # Une modification d'un CSV apres le jalon rend l'empreinte fausse :
        # c'est le cas d'un fichier encore en cours de livraison par Proton.
        tasks = Path(folder) / "tasks.csv"
        tasks.write_text(tasks.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        assert repository.hashes_match() is False


def test_hashes_cover_every_data_file() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_hash_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        hashes = repository.compute_file_hashes()
        assert set(hashes) == {
            "projects.csv",
            "tasks.csv",
            "employees.csv",
            "company_events.csv",
            "activity_log.csv",
        }
        assert all(value for value in hashes.values())


def test_file_sha256_missing_file_is_empty() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_sha_") as folder:
        assert file_sha256(Path(folder) / "absent.csv") == ""


def test_stamp_write_preserves_min_app_version() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_keep_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.sync_min_app_version("0.4.0")
        repository.stamp_write("zzz", 1)
        payload = json.loads((Path(folder) / "meta.json").read_text(encoding="utf-8"))
        assert payload["min_app_version"] == "0.4.0"
        assert payload["write_id"] == "zzz"


LOCK_DIR = "/my-files/Projets/.nsoft-locks"


def _lock_manager(responses):
    runner = _fake_runner(responses)
    cli = ProtonCli("proton-drive.exe", runner=runner)
    manager = ProtonLockManager(cli, LOCK_DIR)
    return manager, runner


def test_acquire_succeeds_on_folder_creation() -> None:
    manager, runner = _lock_manager([(0, "", "")])
    outcome = manager.acquire()
    assert outcome.result is LockResult.ACQUIRED
    assert outcome.may_write is True
    assert runner.calls[0][1:] == [
        "filesystem",
        "create-folder",
        LOCK_DIR,
        "edition",
    ]


def test_acquire_already_locked_is_classified_by_listing() -> None:
    listing = '[{"name":{"ok":true,"value":"edition"},"type":"folder",'
    listing += '"nameAuthor":{"ok":true,"value":"marie@nsoft.fr"},'
    listing += '"creationTime":"2026-09-02T14:02:00.000Z"}]'
    manager, runner = _lock_manager([
        (1, "", "A file or folder with that name already exists"),
        (0, listing, ""),
    ])
    outcome = manager.acquire()
    assert outcome.result is LockResult.ALREADY_LOCKED
    assert outcome.may_write is False
    assert outcome.holder is not None
    assert outcome.holder.email == "marie@nsoft.fr"
    # La creation reste l'unique porte atomique : elle precede la lecture.
    assert runner.calls[0][2] == "create-folder"
    assert runner.calls[1][2] == "list"


def test_acquire_network_error_when_listing_also_fails() -> None:
    manager, _ = _lock_manager([
        (1, "", "peu importe"),
        (1, "", "peu importe"),
    ])
    outcome = manager.acquire()
    assert outcome.result is LockResult.NETWORK_ERROR
    assert outcome.may_write is False


def test_acquire_retries_once_when_lock_absent_after_failure() -> None:
    manager, _ = _lock_manager([
        (1, "", "erreur transitoire"),
        (0, "[]", ""),
        (0, "", ""),
    ])
    outcome = manager.acquire()
    assert outcome.result is LockResult.ACQUIRED


def test_acquire_cli_unavailable() -> None:
    def runner(args, timeout_seconds):
        raise OSError("exe absent")

    cli = ProtonCli("proton-drive.exe", runner=runner)
    outcome = ProtonLockManager(cli, LOCK_DIR).acquire()
    assert outcome.result is LockResult.CLI_UNAVAILABLE
    assert outcome.may_write is False


def test_parse_stamp() -> None:
    assert parse_stamp("stamp-000007-abc123") == Stamp(7, "abc123", "stamp-000007-abc123")
    assert parse_stamp("edition") is None
    assert parse_stamp("stamp-nope-abc") is None


def test_read_stamp_takes_highest_counter() -> None:
    listing = (
        '[{"name":{"ok":true,"value":"stamp-000002-bbb"},"type":"folder"},'
        '{"name":{"ok":true,"value":"stamp-000010-ccc"},"type":"folder"},'
        '{"name":{"ok":true,"value":"edition"},"type":"folder"}]'
    )
    manager, _ = _lock_manager([(0, listing, "")])
    stamp = manager.read_stamp()
    assert stamp is not None
    assert stamp.counter == 10
    assert stamp.write_id == "ccc"


def test_publish_generation_creates_next_counter() -> None:
    manager, runner = _lock_manager([(0, "", "")])
    ticket = manager.publish_generation(Stamp(4, "old", "stamp-000004-old"))
    assert ticket is not None
    assert ticket.generation == 5
    created = runner.calls[0][4]
    assert created.startswith("stamp-000005-")
    assert created.endswith(ticket.write_id)


def test_publish_generation_from_nothing_starts_at_one() -> None:
    manager, runner = _lock_manager([(0, "", "")])
    ticket = manager.publish_generation(None)
    assert ticket is not None
    assert ticket.generation == 1
    assert runner.calls[0][4].startswith("stamp-000001-")


def test_publish_generation_returns_none_on_failure() -> None:
    manager, _ = _lock_manager([(1, "", "echec")])
    assert manager.publish_generation(None) is None


def test_freshness_bootstrap_without_remote_stamp_is_fresh() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        # Dossier partage jamais ecrit par une version a jour : migration.
        assert evaluate_freshness(repository, None) is FreshnessState.FRESH


def test_freshness_matching_generation_and_hashes_is_fresh() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh2_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        stamp = Stamp(3, "aaa", "stamp-000003-aaa")
        assert evaluate_freshness(repository, stamp) is FreshnessState.FRESH


def test_freshness_behind_remote_generation_is_stale() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh3_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        # Un autre poste a publie la generation 4 : la notre est en retard.
        stamp = Stamp(4, "bbb", "stamp-000004-bbb")
        assert evaluate_freshness(repository, stamp) is FreshnessState.STALE


def test_freshness_stale_when_csv_not_yet_delivered() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh4_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        # meta.json est arrive, tasks.csv pas encore : le compteur concorde
        # mais les empreintes non.
        (Path(folder) / "tasks.csv").write_text("", encoding="utf-8")
        stamp = Stamp(3, "aaa", "stamp-000003-aaa")
        assert evaluate_freshness(repository, stamp) is FreshnessState.STALE


def test_freshness_unknown_when_local_ahead_of_remote() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh5_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        # Un poste en avance sur le serveur ne doit jamais etre declare frais.
        stamp = Stamp(2, "old", "stamp-000002-old")
        assert evaluate_freshness(repository, stamp) is FreshnessState.UNKNOWN


def test_freshness_unknown_when_meta_is_corrupt() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh6_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        (Path(folder) / "meta.json").write_text("{tronque", encoding="utf-8")
        # meta.json illisible ne doit jamais passer pour une installation neuve.
        assert evaluate_freshness(repository, None) is FreshnessState.UNKNOWN


def test_freshness_unknown_when_same_counter_different_write() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh7_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        # Deux postes ont publie la meme generation : etat inexplicable.
        stamp = Stamp(3, "bbb", "stamp-000003-bbb")
        assert evaluate_freshness(repository, stamp) is FreshnessState.UNKNOWN


def test_config_roundtrip_keeps_proton_fields() -> None:
    from nsoft_project_manager.config import AppConfig

    config = AppConfig(
        shared_data_folder="C:/partage",
        user_name="Marie",
        proton_cli_path="C:/app/proton-drive.exe",
        proton_remote_lock_dir="/shared-with-me/Projets/.nsoft-locks",
        collaboration_enabled=True,
    )
    assert config.proton_remote_lock_dir.endswith(".nsoft-locks")
    assert config.collaboration_enabled is True


def test_write_guard_publishes_before_local_write() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_guard_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        manager, _ = _lock_manager([
            (0, "[]", ""),   # read_stamp de check_freshness : aucun jalon
            (0, "[]", ""),   # read_stamp de begin_write
            (0, "", ""),     # create-folder du jalon de generation 1
        ])
        guard = WriteGuard(repository, manager)
        assert guard.check_freshness() is FreshnessState.FRESH
        ticket = guard.begin_write()
        assert ticket is not None
        assert ticket.generation == 1
        # Le jalon distant est publie avant que meta.json ne bouge.
        assert repository.local_generation() == (0, "")
        guard.complete_write(ticket)
        assert repository.local_generation() == (1, ticket.write_id)
        assert repository.hashes_match() is True


def test_write_guard_refuses_when_publish_fails() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_guard2_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        manager, _ = _lock_manager([
            (0, "[]", ""),
            (1, "", "echec"),
        ])
        guard = WriteGuard(repository, manager)
        assert guard.begin_write() is None
        # Rien ne doit avoir ete jalonne localement.
        assert repository.local_generation() == (0, "")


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

        # Verrou reellement perime sur le disque : la reprise reste une reprise, elle
        # exige force=True pour que la confirmation reste a la charge de l'appelant.
        lock_path = Path(folder, "edition.lock")
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
        old = (datetime.now() - timedelta(seconds=4000)).strftime("%Y-%m-%d %H:%M:%S")
        payload["heartbeat"] = old
        payload["acquired_at"] = old
        lock_path.write_text(json.dumps(payload), encoding="utf-8")

        assert marie.read_state().is_stale() is True
        assert marie.acquire("auto") is False
        assert marie.acquire("auto", force=True) is True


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


def test_lock_read_state_fails_closed() -> None:
    """Un edition.lock illisible ne doit jamais passer pour un verrou libre."""
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        luc = EditLock(folder, "Luc", host_name="PC-LUC")

        assert marie.acquire("manuel") is True

        # JSON tronque, comme un fichier a moitie livre par Proton Drive.
        Path(folder, "edition.lock").write_text(
            '{"holder_user": "Marie", "claim_id": "abc', encoding="utf-8"
        )

        state = luc.read_state()
        assert state.is_unknown is True
        assert state.is_free is False
        assert state.is_stale() is False
        assert state.is_stale(datetime.now() + timedelta(seconds=4000)) is False

        # Ni prise normale, ni prise forcee : on ne vole pas un verrou qu'on ne sait
        # pas lire.
        assert luc.acquire("auto") is False
        assert luc.acquire("auto", force=True) is False
        assert luc.holds_lock() is False

        # Le detenteur lui-meme ne se croit plus detenteur, et son battement de
        # coeur n'ecrase pas le fichier.
        assert marie.holds_lock() is False
        assert marie.beat().is_unknown is True

        # Une demande de main n'ecrit pas non plus par-dessus l'etat inconnu.
        luc.request()
        assert luc.read_state().is_unknown is True

        # Fichier absent = reellement libre, comportement inchange.
        Path(folder, "edition.lock").unlink()
        assert luc.read_state().is_free is True
        assert luc.acquire("auto") is True


def test_delete_conflict() -> None:
    """La suppression doit aussi refuser un horodatage perime (filet optimiste)."""
    with tempfile.TemporaryDirectory(prefix="nsoft_core_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()

        project = repository.upsert_project({"name": "Projet A"}, "Marie")
        task = repository.upsert_task(
            {"project_id": project["project_id"], "title": "Tache A"}, "Marie"
        )
        employee = repository.upsert_employee({"name": "Camille"}, "Marie")
        event = repository.upsert_event({"title": "Revue"}, "Marie")

        for label, call in (
            ("projet", lambda stamp: repository.delete_project(project["project_id"], "Luc", expected_updated_at=stamp)),
            ("tache", lambda stamp: repository.delete_task(task["task_id"], "Luc", expected_updated_at=stamp)),
            ("collaborateur", lambda stamp: repository.delete_employee(employee["employee_id"], "Luc", expected_updated_at=stamp)),
            ("evenement", lambda stamp: repository.delete_event(event["event_id"], "Luc", expected_updated_at=stamp)),
        ):
            try:
                call("2020-01-01 00:00:00")
            except ConflictError:
                pass
            else:
                raise AssertionError(
                    f"ConflictError attendue a la suppression d'un(e) {label} perime(e)"
                )

        # Rien n'a ete supprime, y compris la tache du projet (cascade).
        assert len(repository.list_projects()) == 1
        assert len(repository.list_tasks()) == 1
        assert len(repository.list_employees()) == 1
        assert len(repository.list_events()) == 1

        # Avec l'horodatage courant, la suppression passe et cascade sur les taches.
        repository.delete_event(
            event["event_id"], "Luc", expected_updated_at=event["updated_at"]
        )
        assert repository.list_events() == []
        repository.delete_project(
            project["project_id"], "Luc", expected_updated_at=project["updated_at"]
        )
        assert repository.list_projects() == []
        assert repository.list_tasks() == []


def test_lock_state_defaults() -> None:
    empty = LockState()
    assert empty.is_free is True
    assert empty.is_stale() is False
    assert empty.holder_label() == ""


def test_parse_app_version() -> None:
    assert parse_app_version("0.3.0") == (0, 3, 0)
    assert parse_app_version(" 0.3.0 ") == (0, 3, 0)
    assert parse_app_version("0.3") == (0, 3, 0)
    assert parse_app_version("1") == (1, 0, 0)
    assert parse_app_version("") == (0, 0, 0)
    assert parse_app_version("pas une version") == (0, 0, 0)
    assert parse_app_version("1.2.3.4") == (1, 2, 3)
    assert parse_app_version("0.3.0-beta") == (0, 3, 0)
    # Comparaison numerique et non lexicographique : "0.10.0" vient apres "0.3.0".
    assert parse_app_version("0.10.0") > parse_app_version("0.3.0")


def test_min_app_version_seeds_and_raises() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_version_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()

        # Dossier neuf : le palier prend la version du premier poste qui l'ouvre.
        assert repository.sync_min_app_version("0.3.0") == "0.3.0"
        # Version identique : palier inchange.
        assert repository.sync_min_app_version("0.3.0") == "0.3.0"
        # Poste en retard : il lit le palier, il ne l'abaisse pas.
        assert repository.sync_min_app_version("0.2.1") == "0.3.0"
        # Poste plus recent : il releve le palier pour toute l'equipe.
        assert repository.sync_min_app_version("0.4.0") == "0.4.0"
        assert repository.sync_min_app_version("0.3.0") == "0.4.0"

        # Les autres cles de meta.json survivent a la mise a jour du palier.
        payload = json.loads((Path(folder) / "meta.json").read_text(encoding="utf-8"))
        assert payload["min_app_version"] == "0.4.0"
        assert payload["storage_type"] == "csv"
        assert payload["created_at"]


def test_min_app_version_unreadable_meta() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_version_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.sync_min_app_version("0.4.0")

        meta_path = Path(folder) / "meta.json"
        corrupt = '{"min_app_version": "0.4'
        meta_path.write_text(corrupt, encoding="utf-8")

        # Un meta.json a moitie synchronise ne doit pas se lire comme "aucun palier".
        try:
            repository.sync_min_app_version("0.3.0")
        except MetaUnavailableError:
            pass
        else:
            raise AssertionError(
                "MetaUnavailableError attendue sur un meta.json illisible"
            )

        # Et surtout : le palier ne doit pas avoir ete abaisse en le reecrivant.
        assert meta_path.read_text(encoding="utf-8") == corrupt


def run() -> None:
    test_cli_success_parses_nodes()
    test_cli_failure_is_not_parsed_as_text()
    test_cli_unavailable_when_runner_raises()
    test_cli_empty_listing_is_ok()
    test_acquire_succeeds_on_folder_creation()
    test_acquire_already_locked_is_classified_by_listing()
    test_acquire_network_error_when_listing_also_fails()
    test_acquire_retries_once_when_lock_absent_after_failure()
    test_acquire_cli_unavailable()
    test_parse_stamp()
    test_read_stamp_takes_highest_counter()
    test_publish_generation_creates_next_counter()
    test_publish_generation_from_nothing_starts_at_one()
    test_publish_generation_returns_none_on_failure()
    test_stamp_write_records_generation_and_hashes()
    test_hashes_cover_every_data_file()
    test_file_sha256_missing_file_is_empty()
    test_stamp_write_preserves_min_app_version()
    test_freshness_bootstrap_without_remote_stamp_is_fresh()
    test_freshness_matching_generation_and_hashes_is_fresh()
    test_freshness_behind_remote_generation_is_stale()
    test_freshness_stale_when_csv_not_yet_delivered()
    test_freshness_unknown_when_local_ahead_of_remote()
    test_freshness_unknown_when_meta_is_corrupt()
    test_freshness_unknown_when_same_counter_different_write()
    test_config_roundtrip_keeps_proton_fields()
    test_write_guard_publishes_before_local_write()
    test_write_guard_refuses_when_publish_fails()
    test_split_and_join_ids()
    test_parse_timestamp()
    test_conflict_detection()
    test_creation_ignores_expected_updated_at()
    test_lock_acquire_and_release()
    test_lock_takeover_when_stale()
    test_lock_requests()
    test_lock_reacquire_preserves_requests()
    test_lock_heartbeat_refreshes()
    test_lock_read_state_fails_closed()
    test_delete_conflict()
    test_parse_app_version()
    test_min_app_version_seeds_and_raises()
    test_min_app_version_unreadable_meta()
    test_lock_state_defaults()


if __name__ == "__main__":
    run()
    print("Core smoke test: OK")
