"""The host status: the figures, the Host page, the warning banner and the command."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import log_in

from repair_tracker import backup, create_app, hoststatus, users
from repair_tracker.db import connect
from repair_tracker.hoststatus import ERROR, INFO, OK, WARN

MEMINFO = """MemTotal:        8000000 kB
MemFree:          500000 kB
MemAvailable:    {available} kB
SwapTotal:       2000000 kB
SwapFree:        1500000 kB
"""
UPDATES = (
    "12 updates can be applied immediately.\n5 of these updates are standard security updates.\n"
)


def put(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


@pytest.fixture
def host(tmp_path):
    """A pretend host: sample /proc, /sys and /run folders and a data folder."""
    proc, sysdir, run = tmp_path / "proc", tmp_path / "sys", tmp_path / "run"
    data = tmp_path / "data"
    data.mkdir()
    put(proc / "meminfo", MEMINFO.format(available=4000000))
    put(proc / "uptime", "93784.50 300000.00\n")
    put(proc / "loadavg", "0.52 0.40 0.31 1/300 4242\n")
    put(sysdir / "class/thermal/thermal_zone0/temp", "52000\n")
    put(sysdir / "class/thermal/thermal_zone0/type", "x86_pkg_temp\n")
    put(tmp_path / "notifier/updates-available", UPDATES)
    put(tmp_path / "os-release", 'NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.5 LTS"\n')
    (data / "uploads").mkdir()
    (data / "repair_tracker.db").write_bytes(b"x" * 2048)
    h = type("Host", (), {})()
    h.tmp, h.proc, h.sys, h.run, h.data = tmp_path, proc, sysdir, run, data
    h.src = hoststatus.Sources(
        data_dir=data,
        upload_dir=data / "uploads",
        database=data / "repair_tracker.db",
        backup_status_file=data / backup.STATUS_NAME,
        proc=proc,
        sys=sysdir,
        run=run,
        update_notifier=tmp_path / "notifier",
        os_release=tmp_path / "os-release",
    )
    return h


def lines(report):
    return {line.label: line for section in report.sections for line in section.lines}


def fake_disk(monkeypatch, percent):
    """Make every disk look `percent` full."""
    monkeypatch.setattr(
        hoststatus,
        "disk_usage",
        lambda path: (100 * 1024**3, percent * 1024**3, (100 - percent) * 1024**3),
    )


# --- formatting and parsing -----------------------------------------------------------


@pytest.mark.parametrize(
    ("count", "text"),
    [(0, "0 B"), (1023, "1023 B"), (1024, "1.0 KB"), (1536, "1.5 KB"), (1024**2, "1.0 MB"),
     (5 * 1024**3, "5.0 GB"), (1500 * 1024**3, "1500.0 GB")],
)  # fmt: skip
def test_human_bytes(count, text):
    assert hoststatus.human_bytes(count) == text


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "under a minute"), (59, "under a minute"), (60, "1 minute"), (125, "2 minutes"),
     (3600, "1 hour, 0 minutes"), (3 * 3600 + 5 * 60, "3 hours, 5 minutes"),
     (86400, "1 day, 0 hours"), (93784, "1 day, 2 hours"), (5 * 86400 + 3600, "5 days, 1 hour")],
)  # fmt: skip
def test_human_duration(seconds, text):
    assert hoststatus.human_duration(seconds) == text


def test_meminfo_is_parsed_and_junk_is_ignored():
    info = hoststatus.parse_meminfo(MEMINFO.format(available=123) + "garbage line\nBad: x kB\n")
    assert info["MemTotal"] == 8000000 and info["MemAvailable"] == 123
    assert hoststatus.parse_meminfo("") == {}


@pytest.mark.parametrize(
    ("text", "expected"), [("93784.5 1.0", 93784.5), ("", None), ("x y", None)]
)
def test_uptime(text, expected):
    assert hoststatus.parse_uptime(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [("0.52 0.40 0.31 1/300 4242", (0.52, 0.40, 0.31)), ("", None), ("a b c", None), ("1 2", None)],
)
def test_loadavg(text, expected):
    assert hoststatus.parse_loadavg(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (UPDATES, (12, 5)),
        (
            "1 update can be applied immediately.\n1 of these updates is a security update.\n",
            (1, 1),
        ),
        ("0 updates can be applied immediately.\n", (0, 0)),
        ("", None),
        ("some other text", None),
    ],
)  # fmt: skip
def test_updates_available(text, expected):
    assert hoststatus.parse_updates(text) == expected


def test_os_release():
    assert (
        hoststatus.parse_os_release('NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.5 LTS"\n')
        == "Ubuntu 24.04.5 LTS"
    )
    assert hoststatus.parse_os_release("PRETTY_NAME=Debian\n") == "Debian"
    assert hoststatus.parse_os_release("NAME=x\n") is None


def test_temperatures_are_read_hottest_first_and_bad_ones_skipped(host):
    put(host.sys / "class/thermal/thermal_zone1/temp", "71500\n")
    put(host.sys / "class/thermal/thermal_zone1/type", "acpitz\n")
    put(host.sys / "class/thermal/thermal_zone2/temp", "not a number\n")
    assert hoststatus.read_temperatures(host.sys) == [("acpitz", 71.5), ("x86_pkg_temp", 52.0)]
    assert hoststatus.read_temperatures(host.tmp / "nowhere") == []


def test_folder_size_counts_files_and_survives_missing_and_unreadable_places(tmp_path):
    put(tmp_path / "a/one", "x" * 100)
    put(tmp_path / "a/b/two", "x" * 50)
    assert hoststatus.folder_size(tmp_path / "a") == (150, 2)
    assert hoststatus.folder_size(tmp_path / "nowhere") == (0, 0)
    (tmp_path / "a/link").symlink_to(tmp_path / "a/one")  # a link is not followed or counted
    assert hoststatus.folder_size(tmp_path / "a") == (150, 2)


def test_disk_usage_reads_the_real_disk_and_gives_none_for_nothing(tmp_path):
    total, used, free = hoststatus.disk_usage(tmp_path)
    assert total > 0 and used >= 0 and free >= 0
    assert hoststatus.disk_usage(tmp_path / "nowhere") is None


# --- the levels -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("percent", "level"), [(0, OK), (84, OK), (85, WARN), (94, WARN), (95, ERROR), (100, ERROR)]
)
def test_disk_levels(host, monkeypatch, percent, level):
    fake_disk(monkeypatch, percent)
    line = lines(hoststatus.collect(host.src))["Disk holding the data"]
    assert line.level == level
    assert f"{percent}% used" in line.value


def test_the_percentage_matches_df_when_some_space_is_reserved(host, monkeypatch):
    # df works out used / (used + available), because the reserved blocks cannot be filled
    # by a normal user. 90 used and 5 available is 95%, not 90%.
    monkeypatch.setattr(hoststatus, "disk_usage", lambda path: (100, 90, 5))
    line = lines(hoststatus.collect(host.src))["Disk holding the data"]
    assert line.value.startswith("95% used") and line.level == ERROR


def test_the_disk_thresholds_can_be_changed(host, monkeypatch):
    fake_disk(monkeypatch, 60)
    strict = hoststatus.Sources(**{**host.src.__dict__, "disk_warn": 50, "disk_error": 70})
    assert lines(hoststatus.collect(strict))["Disk holding the data"].level == WARN


@pytest.mark.parametrize(
    ("available", "level"),
    [(4000000, OK), (900000, OK), (800000, WARN), (400000, ERROR), (0, ERROR)],
)
def test_memory_levels(host, available, level):
    put(host.proc / "meminfo", MEMINFO.format(available=available))
    assert lines(hoststatus.collect(host.src))["Memory"].level == level


def test_memory_and_swap_are_described(host):
    found = lines(hoststatus.collect(host.src))
    assert "(50%)" in found["Memory"].value
    assert found["Swap"].value.startswith("488.3 MB used of 1.9 GB")


def test_no_swap_is_said_so(host):
    put(host.proc / "meminfo", "MemTotal: 8000000 kB\nMemAvailable: 4000000 kB\n")
    assert lines(hoststatus.collect(host.src))["Swap"].value == "None"


@pytest.mark.parametrize(
    ("milli", "level"), [(52000, OK), (79999, OK), (80000, WARN), (94999, WARN), (95000, ERROR)]
)
def test_temperature_levels(host, milli, level):
    put(host.sys / "class/thermal/thermal_zone0/temp", f"{milli}\n")
    assert lines(hoststatus.collect(host.src))["Temperature"].level == level


def test_the_hottest_sensor_is_the_one_shown(host):
    put(host.sys / "class/thermal/thermal_zone1/temp", "83000\n")
    put(host.sys / "class/thermal/thermal_zone1/type", "acpitz\n")
    line = lines(hoststatus.collect(host.src))["Temperature"]
    assert line.value == "83 \u00b0C" and "acpitz" in line.detail and line.level == WARN


def test_a_restart_is_flagged_when_the_file_is_there(host):
    assert lines(hoststatus.collect(host.src))["Restart needed"].level == OK
    put(host.run / "reboot-required", "*** System restart required ***\n")
    line = lines(hoststatus.collect(host.src))["Restart needed"]
    assert line.level == WARN and line.value == "Yes"


def test_the_figures_that_are_simply_shown(host):
    found = lines(hoststatus.collect(host.src))
    assert found["System"].value == "Ubuntu 24.04.5 LTS"
    assert found["Up for"].value == "1 day, 2 hours"
    assert found["Load"].value == "0.52, 0.40, 0.31"
    assert found["Temperature"].value == "52 \u00b0C"
    assert found["Updates waiting"].value == "12, of which 5 security"
    assert found["Database"].value == "2.0 KB"
    assert "Updates waiting" in found and found["Updates waiting"].level == INFO


# --- not available --------------------------------------------------------------------


def test_nothing_breaks_when_the_host_files_are_missing(tmp_path):
    src = hoststatus.Sources(
        data_dir=tmp_path / "nodata",
        upload_dir=tmp_path / "nouploads",
        database=tmp_path / "nodb",
        backup_status_file=tmp_path / "nostatus",
        proc=tmp_path / "x",
        sys=tmp_path / "x",
        run=tmp_path / "x",
        update_notifier=tmp_path / "x",
        os_release=tmp_path / "x",
    )
    report = hoststatus.collect(src)
    found = lines(report)
    for label in ("Memory", "Load", "Up for", "Temperature", "Updates waiting"):
        assert found[label].value == "Not available", label
    assert found["Disk holding the data"].value == "Not available"
    assert found["Database"].value == "Not available"
    assert report.problems() == []
    assert hoststatus.banner_text(report) is None


@pytest.mark.parametrize("junk", ["", "garbage", "MemTotal: lots kB"])
def test_unreadable_contents_are_not_available(host, junk):
    put(host.proc / "meminfo", junk)
    put(host.proc / "loadavg", junk)
    put(host.proc / "uptime", junk)
    found = lines(hoststatus.collect(host.src))
    assert found["Memory"].value == found["Load"].value == found["Up for"].value == "Not available"


# --- disks and backups ----------------------------------------------------------------


def make_backup_folder(tmp_path, generations=2):
    dest = tmp_path / "backups"
    for i in range(generations):
        (dest / backup.ROOT_NAME / "generations" / f"2026121{i}T130000Z").mkdir(parents=True)
    put(dest / backup.ROOT_NAME / "blobs" / "photos" / "x", "x" * 300)
    return dest


def write_status(host, dest=None, ok=True, message="Backup made.", days_ago=0):
    when = datetime.now(UTC).replace(microsecond=0)
    when = when.fromtimestamp(when.timestamp() - days_ago * 86400, UTC)
    status = {"ok": ok, "when": when.strftime("%Y-%m-%dT%H:%M:%SZ"), "message": message}
    if dest:
        status["dest"] = str(dest)
    put(host.data / backup.STATUS_NAME, json.dumps(status))


def test_backups_on_the_same_disk_are_pointed_out(host):
    dest = make_backup_folder(host.tmp)
    write_status(host, dest)
    found = lines(hoststatus.collect(host.src))
    assert "Disk holding the data and backups" in found
    assert "Disk holding the backups" not in found
    assert found["Backups are on the same disk as the data"].level == INFO
    assert (
        "copy the backup folder elsewhere"
        in found["Backups are on the same disk as the data"].detail.lower()
    )


def test_backups_on_another_disk_get_their_own_line(host, monkeypatch):
    dest = make_backup_folder(host.tmp)
    write_status(host, dest)
    monkeypatch.setattr(hoststatus, "_same_disk", lambda a, b: False)
    found = lines(hoststatus.collect(host.src))
    assert "Disk holding the data" in found and "Disk holding the backups" in found
    assert "Backups are on the same disk as the data" not in found


def test_a_full_backup_disk_is_flagged_on_its_own(host, monkeypatch):
    dest = make_backup_folder(host.tmp)
    write_status(host, dest)
    monkeypatch.setattr(hoststatus, "_same_disk", lambda a, b: False)
    monkeypatch.setattr(
        hoststatus,
        "disk_usage",
        lambda path: (100, 97, 3) if Path(path) == dest else (100, 10, 90),
    )
    found = lines(hoststatus.collect(host.src))
    assert found["Disk holding the backups"].level == ERROR
    assert found["Disk holding the data"].level == OK


def test_backup_figures(host):
    dest = make_backup_folder(host.tmp, generations=3)
    write_status(host, dest)
    found = lines(hoststatus.collect(host.src))
    assert found["Backups kept"].value == "3"
    assert found["Backup folder size"].value == "300 B in 1 files"
    assert found["Last backup"].level == OK and "Backup made." in found["Last backup"].value


def test_before_the_first_backup_the_folder_is_not_known(host):
    write_status(host, dest=None)
    found = lines(hoststatus.collect(host.src))
    assert found["Backup folder"].value == "Not known until the next backup"
    assert "Disk holding the data" in found


def test_a_failed_or_old_backup_is_a_problem_on_the_page_but_not_in_the_banner(host):
    write_status(host, ok=False, message="The backup folder was not found.")
    report = hoststatus.collect(host.src)
    line = lines(report)["Last backup"]
    assert line.level == ERROR and "needs attention" in line.detail
    assert line in report.problems()
    assert line not in report.problems(banner_only=True)  # it has its own banner
    write_status(host, days_ago=40)
    assert lines(hoststatus.collect(host.src))["Last backup"].level == ERROR


def test_a_missing_backup_folder_does_not_break_it(host):
    write_status(host, host.tmp / "gone")
    report = hoststatus.collect(host.src)
    found = lines(report)
    assert "Disk holding the data" in found and "Backups kept" not in found
    assert found["Backup folder"].level == WARN and "gone" in found["Backup folder"].detail
    assert found["Backup folder"] not in report.problems(banner_only=True)


def test_quick_mode_skips_the_slow_parts(host):
    write_status(host, make_backup_folder(host.tmp))
    quick = lines(hoststatus.collect(host.src, quick=True))
    assert "Backup folder size" not in quick
    assert "Photos and documents" not in quick
    assert "System" not in quick and "Updates waiting" not in quick
    assert "Restart needed" in quick  # but the restart notice is still worked out
    full = lines(hoststatus.collect(host.src))
    assert "Backup folder size" in full and "Photos and documents" in full


def test_quick_mode_still_finds_every_banner_problem(host, monkeypatch):
    fake_disk(monkeypatch, 90)
    put(host.proc / "meminfo", MEMINFO.format(available=100000))
    put(host.sys / "class/thermal/thermal_zone0/temp", "90000")
    put(host.run / "reboot-required", "x")
    problems = hoststatus.collect(host.src, quick=True).problems(banner_only=True)
    assert {p.label for p in problems} == {
        "Disk holding the data", "Memory", "Temperature", "Restart needed"
    }  # fmt: skip


# --- the banner text ------------------------------------------------------------------


def test_nothing_is_said_when_all_is_well(host):
    assert hoststatus.banner_text(hoststatus.collect(host.src, quick=True)) is None


def test_the_banner_names_each_problem(host, monkeypatch):
    fake_disk(monkeypatch, 90)
    put(host.run / "reboot-required", "x")
    text, level = hoststatus.banner_text(hoststatus.collect(host.src, quick=True))
    assert text.startswith("The host needs attention:")
    assert "disk holding the data is 90% full" in text
    assert "a restart is needed" in text
    assert level == WARN


def test_the_banner_is_a_problem_level_if_any_line_is(host, monkeypatch):
    fake_disk(monkeypatch, 97)
    put(host.run / "reboot-required", "x")
    assert hoststatus.banner_text(hoststatus.collect(host.src, quick=True))[1] == ERROR


# --- recording where the backups are --------------------------------------------------


def test_the_backup_status_records_the_backup_folder(tmp_path):
    data, dest = tmp_path / "data", tmp_path / "dest"
    data.mkdir()
    dest.mkdir()
    backup.write_status(data, True, "ok", dest=dest)
    assert backup.read_dest(data) == str(dest)
    # A later status with no folder given (a restore) keeps the one already recorded.
    backup.write_status(data, False, "Restored.")
    assert backup.read_dest(data) == str(dest)


@pytest.mark.parametrize("text", [None, "", "not json", "[]", '{"dest": 5}', '{"dest": ""}'])
def test_a_missing_or_odd_status_file_has_no_folder(tmp_path, text):
    if text is not None:
        (tmp_path / backup.STATUS_NAME).write_text(text)
    assert backup.read_dest(tmp_path) is None


def test_a_real_backup_records_where_it_went(tmp_path):
    data, dest = tmp_path / "data", tmp_path / "dest"
    data.mkdir()
    dest.mkdir()
    from repair_tracker import db

    db.migrate(str(data / backup.DB_NAME))
    backup.run_backup(data, dest)
    assert backup.read_dest(data) == str(dest)
    with pytest.raises(backup.BackupError):
        backup.run_backup(data, tmp_path / "missing")
    assert backup.read_dest(data) == str(tmp_path / "missing")  # a failure names it too


def test_sources_come_from_the_app_config(app, tmp_path):
    app.config["HOST_PROC_DIR"] = str(tmp_path / "proc")
    src = hoststatus.Sources.from_config(app.config)
    assert src.proc == tmp_path / "proc"
    assert src.sys == Path("/sys") and src.run == Path("/run")
    assert src.database == Path(app.config["DATABASE"])
    assert (src.disk_warn, src.disk_error) == (85, 95)


# --- the Host page --------------------------------------------------------------------


@pytest.fixture
def signed_in(client, user):
    log_in(client)
    return client


def point_at(app, host):
    app.config.update(
        HOST_PROC_DIR=str(host.proc),
        HOST_SYS_DIR=str(host.sys),
        HOST_RUN_DIR=str(host.run),
        HOST_UPDATE_NOTIFIER_DIR=str(host.tmp / "notifier"),
        HOST_OS_RELEASE=str(host.tmp / "os-release"),
    )


def test_the_host_page_needs_a_login(client):
    response = client.get("/host")
    assert response.status_code == 302 and "/login" in response.headers["Location"]


def test_the_host_page_shows_the_figures(app, host, signed_in):
    point_at(app, host)
    html = signed_in.get("/host").get_data(as_text=True)
    shown = (
        "<h1>Host</h1>",
        "Ubuntu 24.04.5 LTS",
        "1 day, 2 hours",
        "0.52, 0.40, 0.31",
        "52 \u00b0C",
        "12, of which 5 security",
        "Not known until the next backup",
    )
    for text in shown:
        assert text in html, text
    assert "Checked " in html


def test_the_host_page_says_when_nothing_needs_attention(app, host, signed_in):
    point_at(app, host)
    app.config["HOST_DISK_WARN_PERCENT"] = 101
    app.config["HOST_DISK_ERROR_PERCENT"] = 102
    write_status(host)
    app.config["BACKUP_STATUS_FILE"] = str(host.data / backup.STATUS_NAME)
    assert "Nothing needs attention." in signed_in.get("/host").get_data(as_text=True)


def test_the_host_page_marks_problems_in_words_not_only_colour(app, host, signed_in):
    point_at(app, host)
    put(host.run / "reboot-required", "x")
    app.config["HOST_DISK_WARN_PERCENT"] = 0
    html = signed_in.get("/host").get_data(as_text=True)
    assert "need attention" in html
    assert 'class="status-warn">Warning<' in html
    assert "Restart needed" in html


def test_the_host_page_says_not_available_where_there_is_no_proc(app, signed_in, tmp_path):
    app.config["HOST_PROC_DIR"] = str(tmp_path / "nope")
    html = signed_in.get("/host").get_data(as_text=True)
    assert "Not available" in html and "Disk holding" in html


def test_values_are_escaped(app, host, signed_in):
    point_at(app, host)
    put(host.tmp / "os-release", 'PRETTY_NAME="<script>alert(1)</script>"\n')
    html = signed_in.get("/host").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html


def test_the_reports_page_links_to_the_host_page(signed_in):
    assert 'href="/host"' in signed_in.get("/reports").get_data(as_text=True)


# --- the banner on every page ---------------------------------------------------------


def banner_app(tmp_path, **config):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "k",
            "DATABASE": str(tmp_path / "x.db"),
            "UPLOAD_DIR": str(tmp_path / "up"),
            "HOST_BANNER": True,
            **config,
        },
        instance_path=str(tmp_path / "instance"),
    )
    conn = connect(app.config["DATABASE"])
    users.create_user(conn, "alice", "correct horse battery")
    conn.close()
    return app


def test_the_banner_shows_on_every_signed_in_page_with_a_link(tmp_path):
    app = banner_app(tmp_path, HOST_DISK_WARN_PERCENT=0)  # every disk counts as too full
    client = app.test_client()
    log_in(client)
    for url in ("/items", "/stock", "/documents", "/reports", "/host"):
        html = client.get(url).get_data(as_text=True)
        assert "The host needs attention:" in html, url
        assert 'class="flash warn banner"' in html, url
        assert 'href="/host">Host status</a>' in html, url


def test_the_banner_is_a_problem_style_at_the_error_level(tmp_path):
    app = banner_app(tmp_path, HOST_DISK_WARN_PERCENT=0, HOST_DISK_ERROR_PERCENT=0)
    client = app.test_client()
    log_in(client)
    assert 'class="flash error banner"' in client.get("/items").get_data(as_text=True)


def test_there_is_no_banner_when_all_is_well_or_it_is_off_or_nobody_is_signed_in(tmp_path):
    ok = banner_app(tmp_path / "a", HOST_DISK_WARN_PERCENT=101, HOST_DISK_ERROR_PERCENT=102)
    client = ok.test_client()
    log_in(client)
    assert "The host needs attention" not in client.get("/items").get_data(as_text=True)

    off = banner_app(tmp_path / "b", HOST_BANNER=False, HOST_DISK_WARN_PERCENT=0)
    client = off.test_client()
    log_in(client)
    assert "The host needs attention" not in client.get("/items").get_data(as_text=True)

    on = banner_app(tmp_path / "c", HOST_DISK_WARN_PERCENT=0)
    assert "The host needs attention" not in on.test_client().get("/login").get_data(as_text=True)


def test_the_banner_can_be_switched_off_with_a_setting(tmp_path, monkeypatch):
    monkeypatch.setenv("REPAIR_TRACKER_HOST_BANNER", "0")
    assert (
        create_app({"TESTING": True, "SECRET_KEY": "k"}, str(tmp_path / "a")).config["HOST_BANNER"]
        is False
    )
    monkeypatch.setenv("REPAIR_TRACKER_HOST_BANNER", "1")
    assert (
        create_app({"TESTING": True, "SECRET_KEY": "k"}, str(tmp_path / "b")).config["HOST_BANNER"]
        is True
    )
    monkeypatch.delenv("REPAIR_TRACKER_HOST_BANNER")
    assert (
        create_app({"TESTING": True, "SECRET_KEY": "k"}, str(tmp_path / "c")).config["HOST_BANNER"]
        is True
    )


def test_the_banner_does_not_walk_the_photo_folders(tmp_path, monkeypatch):
    def boom(path):
        raise AssertionError("walked a folder on every page")

    app = banner_app(tmp_path, HOST_DISK_WARN_PERCENT=0)
    client = app.test_client()
    log_in(client)
    monkeypatch.setattr(hoststatus, "folder_size", boom)
    assert client.get("/items").status_code == 200


# --- the command ----------------------------------------------------------------------


def test_the_command_prints_each_section(app, host):
    point_at(app, host)
    result = app.test_cli_runner().invoke(args=["host-status"])
    assert result.exit_code == 0, result.output
    for text in ("DISK", "HOST", "UPDATES", "BACKUPS", "DATA", "Ubuntu 24.04.5 LTS", "52 \u00b0C"):
        assert text in result.output, text


def test_the_command_lists_problems_and_check_gives_a_failing_exit_code(app, host):
    app.config.update(HOST_PROC_DIR=str(host.proc), HOST_DISK_WARN_PERCENT=0)
    plain = app.test_cli_runner().invoke(args=["host-status"])
    assert plain.exit_code == 0
    assert "[Warning]" in plain.output and "need attention" in plain.output
    checked = app.test_cli_runner().invoke(args=["host-status", "--check"])
    assert checked.exit_code == 1


def test_check_passes_when_nothing_needs_attention(app, host):
    point_at(app, host)
    app.config.update(HOST_DISK_WARN_PERCENT=101, HOST_DISK_ERROR_PERCENT=102)
    result = app.test_cli_runner().invoke(args=["host-status", "--check"])
    assert result.exit_code == 0 and "Nothing needs attention." in result.output


def test_the_host_page_and_command_only_read(app, host, signed_in):
    point_at(app, host)
    write_status(host, make_backup_folder(host.tmp))
    folders = [
        host.proc,
        host.sys,
        host.run,
        host.tmp / "notifier",
        host.data,
        host.tmp / "backups",
    ]

    def snapshot():
        return sorted(
            (str(p), p.stat().st_mtime_ns, p.stat().st_size)
            for folder in folders
            for p in folder.rglob("*")
            if p.is_file()
        )

    before = snapshot()
    assert before
    assert signed_in.get("/host").status_code == 200
    assert app.test_cli_runner().invoke(args=["host-status"]).exit_code == 0
    assert snapshot() == before
