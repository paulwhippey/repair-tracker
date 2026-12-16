"""The script that fills a database with made-up data for trying the app out."""

import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from repair_tracker import create_app, history, stock
from repair_tracker.db import connect
from tests.conftest import log_in

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "load_test_data.py"


def run(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=120
    )


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    folder = tmp_path_factory.mktemp("demo") / "data"
    result = run("--instance", str(folder), "--seed", "7")
    assert result.returncode == 0, result.stderr + result.stdout
    return folder


def test_the_data_passes_the_app_own_checks(demo):
    conn = connect(str(demo / "repair_tracker.db"))
    assert stock.check_consistency(conn) == []
    assert history.check_consistency(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 36
    low = conn.execute("SELECT COUNT(*) FROM components WHERE quantity <= min_quantity").fetchone()
    assert low[0] >= 1
    conn.close()


def test_nothing_is_dated_in_the_future(demo):
    conn = connect(str(demo / "repair_tracker.db"))
    today = date.today().isoformat()
    for table, column in (
        ("items", "acquired_on"),
        ("items", "sold_on"),
        ("status_changes", "created_at"),
        ("parts_used", "created_at"),
        ("stock_movements", "created_at"),
    ):
        latest = conn.execute(f"SELECT MAX({column}) FROM {table}").fetchone()[0]  # noqa: S608
        assert latest is None or latest[:10] <= today, (table, column, latest)
    conn.close()


def test_every_page_works_and_the_reports_have_figures(demo):
    app = create_app({"TESTING": True}, instance_path=str(demo))
    client = app.test_client()
    assert log_in(client, "alice", "test-password-123").status_code == 302
    for url in ("/reports", "/items", "/stock", "/stock?low=1", "/documents", "/search?q=marantz"):
        assert client.get(url).status_code == 200, url
    conn = connect(str(demo / "repair_tracker.db"))
    for (item_id,) in conn.execute("SELECT id FROM items"):
        assert client.get(f"/items/{item_id}").status_code == 200, item_id
    document = conn.execute("SELECT id FROM documents").fetchone()[0]
    assert client.get(f"/documents/{document}").status_code == 200
    conn.close()
    money = client.get(f"/reports/money.csv?year={date.today().year}").get_data(as_text=True)
    assert "Total" in money


def test_it_will_not_add_to_a_database_that_has_items(demo):
    result = run("--instance", str(demo))
    assert result.returncode == 1
    assert "--reset" in result.stderr + result.stdout


def test_a_reset_with_the_same_seed_gives_the_same_data(demo, tmp_path):
    def dump(folder):
        conn = connect(str(folder / "repair_tracker.db"))
        rows = conn.execute(
            "SELECT item_ref, make, model, purchase_pence, sale_pence, status FROM items"
        ).fetchall()
        conn.close()
        return [tuple(r) for r in rows]

    other = tmp_path / "again"
    assert run("--instance", str(other), "--seed", "7").returncode == 0
    assert dump(other) == dump(demo)


@pytest.mark.parametrize("folder", ["/var/lib/repair-tracker", "/opt/repair-tracker", "/etc/x"])
def test_it_refuses_to_touch_host_folders(folder):
    result = run("--instance", folder, "--reset")
    assert result.returncode == 1
    assert "development machine" in result.stderr + result.stdout


def test_a_relative_instance_folder_is_accepted(demo, monkeypatch):
    # "REPAIR_TRACKER_INSTANCE=instance-demo flask run" gives a relative path.
    monkeypatch.chdir(demo.parent)
    monkeypatch.setenv("REPAIR_TRACKER_INSTANCE", demo.name)
    app = create_app({"TESTING": True})
    assert Path(app.instance_path) == demo.resolve()
    assert app.test_client().get("/login").status_code == 200
