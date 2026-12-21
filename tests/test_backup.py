import hashlib
import json
import os
import sqlite3
import stat
import time
from datetime import UTC, datetime, timedelta

import pytest

from repair_tracker import backup, db, images, items, users

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360f8cf000002020100a9c5a2c60000000049454e44ae426082"
)
PDF = b"%PDF-1.7\n1 0 obj\n<< >>\nendobj\n%%EOF\n"
T0 = datetime(2026, 12, 11, 13, 0, 0, tzinfo=UTC)


def later(hours=0, days=0):
    return T0 + timedelta(hours=hours, days=days)


@pytest.fixture
def data(tmp_path):
    """A host's data folder: a migrated database with an item, a photo and a PDF."""
    folder = tmp_path / "data"
    folder.mkdir()
    db.migrate(str(folder / backup.DB_NAME))
    conn = db.connect(str(folder / backup.DB_NAME))
    uid = users.create_user(conn, "alice", "correct horse battery")
    items.create_item(
        conn,
        uid,
        {"make": "Marantz", "model": "2270", "fault": "Hum", "purchase_pence": 0, "fees_pence": 0,
         "acquired_on": "2026-12-01"},
    )  # fmt: skip
    conn.close()
    images.store(str(folder / "uploads"), PNG, "png", folder="photos")
    images.store(str(folder / "uploads"), PDF, "pdf", folder="documents")
    return folder


@pytest.fixture
def stick(tmp_path):
    """Where the encrypted stick would be mounted."""
    folder = tmp_path / "stick"
    folder.mkdir()
    return folder


def sha(data_bytes):
    return hashlib.sha256(data_bytes).hexdigest()


def generation_dir(stick, name):
    return stick / backup.ROOT_NAME / "generations" / name


def read_status(data):
    return json.loads((data / backup.STATUS_NAME).read_text())


# --- making a backup ------------------------------------------------------------------


def test_a_backup_holds_the_database_the_files_and_a_manifest(data, stick):
    result = backup.run_backup(data, stick, now=T0)
    assert result["generation"] == "20261211T130000Z"
    folder = generation_dir(stick, result["generation"])
    assert sorted(p.name for p in folder.iterdir()) == ["manifest.json", backup.DB_NAME]
    manifest = json.loads((folder / "manifest.json").read_text())
    assert manifest["format"] == 1
    assert manifest["db"]["sha256"] == backup.sha256_file(folder / backup.DB_NAME)
    assert {(b["folder"], b["name"]) for b in manifest["blobs"]} == {
        ("photos", f"{sha(PNG)}.png"),
        ("documents", f"{sha(PDF)}.pdf"),
    }
    assert (stick / backup.ROOT_NAME / "blobs" / "photos" / f"{sha(PNG)}.png").read_bytes() == PNG


def test_the_copied_database_is_complete_and_stands_alone(data, stick):
    backup.run_backup(data, stick, now=T0)
    folder = generation_dir(stick, "20261211T130000Z")
    copy = sqlite3.connect(str(folder / backup.DB_NAME))
    assert copy.execute("SELECT make FROM items").fetchone()[0] == "Marantz"
    assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert copy.execute("PRAGMA journal_mode").fetchone()[0] == "delete"  # one file, no -wal
    copy.close()
    assert not list(folder.glob("*-wal")) and not list(folder.glob("*-shm"))


def test_a_backup_made_while_the_app_is_writing_is_consistent(data, stick):
    # A second connection has changes it has not saved. The backup must show only what was
    # saved, which is what makes the copy trustworthy.
    writer = db.connect(str(data / backup.DB_NAME))
    writer.execute("UPDATE items SET make = 'Unsaved change'")  # opens a transaction
    backup.run_backup(data, stick, now=T0)
    writer.rollback()
    writer.close()
    copy = sqlite3.connect(str(generation_dir(stick, "20261211T130000Z") / backup.DB_NAME))
    assert copy.execute("SELECT make FROM items").fetchone()[0] == "Marantz"
    copy.close()


def test_files_are_not_copied_again_in_later_backups(data, stick):
    first = backup.run_backup(data, stick, now=T0)
    second = backup.run_backup(data, stick, now=later(hours=24))
    assert (first["copied"], second["copied"]) == (2, 0)
    assert second["total_files"] == 2
    assert len(list((stick / backup.ROOT_NAME / "blobs" / "photos").iterdir())) == 1
    # A new photo is the only thing copied next time.
    images.store(str(data / "uploads"), PNG + b"x", "png", folder="photos")
    third = backup.run_backup(data, stick, now=later(hours=48))
    assert (third["copied"], third["total_files"]) == (1, 3)


def test_a_second_run_soon_after_the_first_is_skipped(data, stick):
    backup.run_backup(data, stick, now=T0)
    result = backup.run_backup(data, stick, min_interval_hours=6, now=later(hours=2))
    assert result["skipped"] is True
    assert backup.list_generations(stick) == ["20261211T130000Z"]
    assert read_status(data)["ok"] is True
    assert "No new backup needed" in read_status(data)["message"]


def test_force_makes_a_backup_anyway_and_later_runs_are_not_skipped(data, stick):
    backup.run_backup(data, stick, now=T0)
    backup.run_backup(data, stick, force=True, now=later(hours=1))
    backup.run_backup(data, stick, min_interval_hours=6, now=later(hours=8))
    assert len(backup.list_generations(stick)) == 3


def test_only_the_newest_backups_are_kept(data, stick):
    for day in range(5):
        backup.run_backup(data, stick, keep=3, now=later(days=day))
    assert backup.list_generations(stick) == [
        "20261213T130000Z",
        "20261214T130000Z",
        "20261215T130000Z",
    ]
    # The files stay, since later backups may still need them.
    assert len(list((stick / backup.ROOT_NAME / "blobs" / "photos").iterdir())) == 1


def test_a_half_finished_backup_is_never_listed_and_old_ones_are_cleared(data, stick):
    leftover = generation_dir(stick, ".tmp-20260101T000000Z")
    leftover.mkdir(parents=True)
    old = (T0 - timedelta(days=3)).timestamp()
    os.utime(leftover, (old, old))
    assert backup.list_generations(stick) == []
    backup.run_backup(data, stick, now=T0)
    assert backup.list_generations(stick) == ["20261211T130000Z"]
    assert not leftover.exists()


def test_a_crash_part_way_leaves_nothing_that_looks_finished(data, stick, monkeypatch):
    def explode(*args, **kwargs):
        raise OSError("the stick was pulled out")

    monkeypatch.setattr(backup, "_copy_blob", explode)
    with pytest.raises(backup.BackupError, match="stick was pulled out"):
        backup.run_backup(data, stick, now=T0)
    assert backup.list_generations(stick) == []
    assert not list(generation_dir(stick, "").parent.glob(".tmp-*"))
    status = read_status(data)
    assert status["ok"] is False and "pulled out" in status["message"]


def test_a_damaged_live_file_is_skipped_and_flagged_but_the_backup_is_made(data, stick):
    bad = data / "uploads" / "photos" / f"{sha(b'something else')}.png"
    bad.write_bytes(PNG)  # its name says it is a different file
    result = backup.run_backup(data, stick, now=T0)
    assert result["generation"] in backup.list_generations(stick)
    assert [entry["name"] for entry in result["damaged"]] == [bad.name]
    manifest = json.loads(
        (generation_dir(stick, result["generation"]) / "manifest.json").read_text()
    )
    assert bad.name not in [b["name"] for b in manifest["blobs"]]
    assert result["total_files"] == 2  # the good photo and the PDF
    status = read_status(data)
    assert status["ok"] is False and "damaged" in status["message"]
    assert not (stick / backup.ROOT_NAME / "blobs" / "photos" / bad.name).exists()


def test_a_wrong_sized_copy_on_the_stick_is_replaced(data, stick):
    backup.run_backup(data, stick, now=T0)
    copy = stick / backup.ROOT_NAME / "blobs" / "photos" / f"{sha(PNG)}.png"
    copy.write_bytes(b"truncated")
    result = backup.run_backup(data, stick, now=later(days=1))
    assert result["copied"] == 1
    assert copy.read_bytes() == PNG


def test_files_that_are_not_photos_or_pdfs_are_ignored(data, stick):
    (data / "uploads" / "photos" / "notes.txt").write_text("hi")
    (data / "uploads" / "photos" / "partial.tmp").write_text("hi")
    (data / "uploads" / "photos" / f"{sha(b'x')}.exe").write_text("hi")
    (data / "uploads" / "other").mkdir()
    (data / "uploads" / "other" / f"{sha(b'y')}.png").write_text("hi")
    assert len(backup.list_blobs(data)) == 2


def test_backing_up_with_no_database_fails_clearly_and_flags_it(data, stick):
    (data / backup.DB_NAME).unlink()
    with pytest.raises(backup.BackupError, match="database was not found"):
        backup.run_backup(data, stick, now=T0)
    assert read_status(data)["ok"] is False
    assert backup.list_generations(stick) == []


def test_backing_up_to_a_missing_folder_fails_clearly(data, tmp_path):
    with pytest.raises(backup.BackupError, match="does not exist"):
        backup.run_backup(data, tmp_path / "no-stick", now=T0)


def test_files_on_the_stick_are_not_world_readable(data, stick):
    backup.run_backup(data, stick, now=T0)
    for path in (stick / backup.ROOT_NAME).rglob("*"):
        if path.is_file():
            assert not stat.S_IMODE(path.stat().st_mode) & 0o007, path


# --- checking a backup ----------------------------------------------------------------


@pytest.fixture
def made(data, stick):
    backup.run_backup(data, stick, now=T0)
    return "20261211T130000Z"


def test_a_good_backup_verifies(stick, made):
    assert backup.verify_generation(stick, made) == []


def test_verify_notices_a_changed_database_copy(stick, made):
    path = generation_dir(stick, made) / backup.DB_NAME
    path.write_bytes(path.read_bytes() + b"x")
    assert any("checksum" in p for p in backup.verify_generation(stick, made))


def test_verify_notices_a_missing_or_damaged_file(stick, made):
    blobs = stick / backup.ROOT_NAME / "blobs"
    (blobs / "photos" / f"{sha(PNG)}.png").write_bytes(b"damaged")
    (blobs / "documents" / f"{sha(PDF)}.pdf").unlink()
    problems = " ".join(backup.verify_generation(stick, made))
    assert "damaged" in problems and "missing" in problems


@pytest.mark.parametrize(
    "contents",
    ["not json", "{}", '{"format": 99}', json.dumps({"format": 1, "db": {}, "blobs": [None]})],
)
def test_verify_notices_a_bad_manifest(stick, made, contents):
    (generation_dir(stick, made) / "manifest.json").write_text(contents)
    assert backup.verify_generation(stick, made) != []


@pytest.mark.parametrize(
    "entry",
    [
        {"folder": "photos", "name": "../../etc/passwd"},
        {"folder": "../photos", "name": f"{sha(PNG)}.png"},
        {"folder": "photos", "name": f"{sha(PNG)}.exe"},
        {"folder": "documents", "name": f"{sha(PNG)}.png"},
        {"folder": "photos"},
    ],
)
def test_a_manifest_cannot_name_files_outside_the_allowed_set(stick, made, entry):
    path = generation_dir(stick, made) / "manifest.json"
    manifest = json.loads(path.read_text())
    manifest["blobs"].append(entry)
    path.write_text(json.dumps(manifest))
    problems = backup.verify_generation(stick, made)
    # Refused for what it is, not merely because the file it names is missing.
    assert any("not allowed" in p or "malformed" in p for p in problems), problems


# --- restoring ------------------------------------------------------------------------


def test_restoring_onto_a_fresh_host_brings_everything_back(data, stick, tmp_path, made):
    fresh = tmp_path / "fresh"
    result = backup.restore(fresh, stick, "latest", now=later(days=1))
    assert result["files_restored"] == 2 and result["kept_aside"] is None
    conn = db.connect(str(fresh / backup.DB_NAME))
    assert conn.execute("SELECT make FROM items").fetchone()[0] == "Marantz"
    assert conn.execute("SELECT username FROM users").fetchone()[0] == "alice"
    conn.close()
    assert (fresh / "uploads" / "photos" / f"{sha(PNG)}.png").read_bytes() == PNG
    assert (fresh / "uploads" / "documents" / f"{sha(PDF)}.pdf").read_bytes() == PDF
    assert backup.verify_generation(stick, made) == []


def test_a_restored_database_works_with_the_app(data, stick, tmp_path, made):
    from repair_tracker import create_app

    fresh = tmp_path / "fresh"
    backup.restore(fresh, stick, "latest")
    app = create_app(
        {"TESTING": True, "SECRET_KEY": "k", "DATABASE": str(fresh / backup.DB_NAME),
         "UPLOAD_DIR": str(fresh / "uploads")},
        instance_path=str(fresh),
    )  # fmt: skip
    with app.app_context():
        assert db.get_db().execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
        # The search index travelled with the database.
        found = (
            db.get_db()
            .execute("SELECT rowid FROM items_fts WHERE items_fts MATCH '\"marantz\"'")
            .fetchall()
        )
        assert len(found) == 1


def test_restoring_over_an_existing_database_keeps_the_old_one_aside(data, stick, made):
    live = sqlite3.connect(str(data / backup.DB_NAME))
    live.execute("UPDATE items SET make = 'Changed since the backup'")
    live.commit()
    live.close()
    result = backup.restore(data, stick, made, now=later(days=2))
    aside = result["kept_aside"]
    assert aside is not None and aside.name == "before-restore-20261213T130000Z"
    old = sqlite3.connect(str(aside / backup.DB_NAME))
    assert old.execute("SELECT make FROM items").fetchone()[0] == "Changed since the backup"
    old.close()
    restored = sqlite3.connect(str(data / backup.DB_NAME))
    assert restored.execute("SELECT make FROM items").fetchone()[0] == "Marantz"
    restored.close()


def test_a_damaged_backup_is_refused_and_the_live_data_is_untouched(data, stick, made):
    before = backup.sha256_file(data / backup.DB_NAME)
    path = generation_dir(stick, made) / backup.DB_NAME
    path.write_bytes(path.read_bytes() + b"x")
    with pytest.raises(backup.BackupError, match="damaged, so nothing was restored"):
        backup.restore(data, stick, made)
    assert backup.sha256_file(data / backup.DB_NAME) == before
    assert not list(data.glob("before-restore-*"))


def test_latest_means_the_newest_backup(data, stick):
    backup.run_backup(data, stick, now=T0)
    conn = db.connect(str(data / backup.DB_NAME))
    conn.execute("UPDATE items SET make = 'Second'")
    conn.commit()
    conn.close()
    backup.run_backup(data, stick, now=later(days=1))
    fresh = data.parent / "fresh"
    backup.restore(fresh, stick, "latest")
    check = sqlite3.connect(str(fresh / backup.DB_NAME))
    assert check.execute("SELECT make FROM items").fetchone()[0] == "Second"
    check.close()
    older = data.parent / "older"
    backup.restore(older, stick, "20261211T130000Z")
    check = sqlite3.connect(str(older / backup.DB_NAME))
    assert check.execute("SELECT make FROM items").fetchone()[0] == "Marantz"
    check.close()


def test_restoring_something_that_does_not_exist_names_what_there_is(data, stick, made, tmp_path):
    with pytest.raises(
        backup.BackupError, match="no backup called 20200101T000000Z.*Available: 2026"
    ):
        backup.restore(tmp_path / "x", stick, "20200101T000000Z")
    with pytest.raises(backup.BackupError, match="no backups in the backup folder"):
        backup.restore(tmp_path / "x", tmp_path / "empty", "latest")


def test_a_restore_flags_that_a_new_backup_is_due(data, stick, made, tmp_path):
    fresh = tmp_path / "fresh"
    backup.restore(fresh, stick, "latest")
    status = read_status(fresh)
    assert status["ok"] is False and "Restored from backup" in status["message"]


def test_a_restore_can_be_repeated_without_copying_files_again(data, stick, made, tmp_path):
    fresh = tmp_path / "fresh"
    backup.restore(fresh, stick, "latest")
    again = backup.restore(fresh, stick, "latest", now=later(days=1))
    assert again["files_restored"] == 0
    assert again["kept_aside"] is not None


# --- the safety copy taken before an upgrade ------------------------------------------


def test_a_snapshot_is_a_working_copy_and_only_a_few_are_kept(data):
    paths = [backup.snapshot(data, keep=2, now=later(days=day)) for day in range(4)]
    assert sorted(p.name for p in paths[0].parent.glob("*.db")) == [
        "20261213T130000Z.db",
        "20261214T130000Z.db",
    ]
    copy = sqlite3.connect(str(paths[-1]))
    assert copy.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 1
    copy.close()


# --- the status and the warning ------------------------------------------------------


def test_no_warning_after_a_good_recent_backup(data, stick):
    backup.run_backup(data, stick, now=T0)
    assert backup.banner_message(data / backup.STATUS_NAME, now=later(days=3)) is None


def test_warning_after_a_failed_backup(data):
    backup.write_status(data, False, "The backup stick was not found.", now=T0)
    message = backup.banner_message(data / backup.STATUS_NAME, now=later(hours=1))
    assert "needs attention" in message and "stick was not found" in message


def test_warning_when_no_backup_has_been_made_for_a_long_time(data, stick):
    backup.run_backup(data, stick, now=T0)
    assert backup.banner_message(data / backup.STATUS_NAME, 30, now=later(days=29)) is None
    assert "31 days" in backup.banner_message(data / backup.STATUS_NAME, 30, now=later(days=31))


def test_no_warning_when_there_is_no_status_file(tmp_path):
    assert backup.banner_message(tmp_path / "nothing.json") is None


@pytest.mark.parametrize(
    "text", ["", "not json", "[]", "{}", '{"ok": true}', '{"ok": true, "when": "yesterday"}']
)
def test_an_unreadable_status_file_is_a_warning_not_a_crash(tmp_path, text):
    path = tmp_path / "status.json"
    path.write_text(text)
    assert "cannot be read" in backup.banner_message(path)


def test_a_very_long_message_is_cut(data):
    backup.write_status(data, False, "x" * 5000, now=T0)
    assert len(read_status(data)["message"]) == 300


# --- the command line -----------------------------------------------------------------


def test_command_line_run_list_verify_restore(data, stick, tmp_path, capsys):
    assert backup.main(["run", "--data", str(data), "--dest", str(stick), "--force"]) == 0
    assert "Backed up as" in capsys.readouterr().out
    assert backup.main(["list", "--dest", str(stick)]) == 0
    name = capsys.readouterr().out.strip()
    assert backup.main(["verify", "--dest", str(stick)]) == 0
    assert "is intact" in capsys.readouterr().out
    fresh = tmp_path / "fresh"
    assert (
        backup.main(["restore", "--data", str(fresh), "--src", str(stick), "--generation", name])
        == 0
    )
    assert "Restored backup" in capsys.readouterr().out


def test_command_line_reports_failures_with_a_nonzero_exit(data, tmp_path, capsys):
    failed = backup.EXIT_HANDLED_FAILURE
    assert backup.main(["run", "--data", str(data), "--dest", str(tmp_path / "nope")]) == failed
    assert "does not exist" in capsys.readouterr().err
    assert backup.main(["verify", "--dest", str(tmp_path)]) == failed
    assert backup.main(["restore", "--data", str(tmp_path / "d"), "--src", str(tmp_path)]) == failed


def test_command_line_status_and_snapshot(data, capsys):
    assert backup.main(["status", "--data", str(data), "--fail", "The stick was not found."]) == 0
    assert read_status(data) == {
        **read_status(data),
        "ok": False,
        "message": "The stick was not found.",
    }
    assert backup.main(["snapshot", "--data", str(data)]) == 0
    assert "Saved" in capsys.readouterr().out


# --- a backup that does not touch the status the app shows ---------------------------


def test_a_backup_made_without_recording_leaves_the_status_file_alone(data, stick):
    backup.run_backup(data, stick, record=False)
    assert not (data / backup.STATUS_NAME).exists()
    assert len(backup.list_generations(stick)) == 1


def test_a_failure_without_recording_is_still_raised_but_not_written(data, tmp_path):
    with pytest.raises(backup.BackupError):
        backup.run_backup(data, tmp_path / "nowhere", record=False)
    assert not (data / backup.STATUS_NAME).exists()


def test_recording_is_the_default_and_a_failure_is_written(data, tmp_path):
    with pytest.raises(backup.BackupError):
        backup.run_backup(data, tmp_path / "nowhere")
    assert read_status(data)["ok"] is False


def test_the_command_line_flag_does_the_same(data, stick):
    assert backup.main(["run", "--data", str(data), "--dest", str(stick), "--no-status"]) == 0
    assert not (data / backup.STATUS_NAME).exists()
    time.sleep(1.1)  # a backup is named for the second it was made in
    assert backup.main(["run", "--data", str(data), "--dest", str(stick), "--force"]) == 0
    assert read_status(data)["ok"] is True


def test_an_existing_status_is_not_overwritten_by_a_second_copy(data, stick, tmp_path):
    backup.run_backup(data, stick)
    before = (data / backup.STATUS_NAME).read_text()
    other = tmp_path / "other"
    other.mkdir()
    backup.run_backup(data, other, record=False)
    assert (data / backup.STATUS_NAME).read_text() == before
