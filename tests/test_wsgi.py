import importlib
import sys
from pathlib import Path


def load_wsgi(monkeypatch, instance):
    monkeypatch.setenv("REPAIR_TRACKER_INSTANCE", str(instance))
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parent.parent))
    sys.modules.pop("wsgi", None)
    return importlib.import_module("wsgi")


def test_wsgi_app_keeps_its_data_in_the_instance_folder(tmp_path, monkeypatch):
    module = load_wsgi(monkeypatch, tmp_path / "var-lib")
    app = module.app
    assert app.instance_path == str(tmp_path / "var-lib")
    assert app.config["DATABASE"] == str(tmp_path / "var-lib" / "repair_tracker.db")
    assert app.config["UPLOAD_DIR"] == str(tmp_path / "var-lib" / "uploads")
    assert (tmp_path / "var-lib" / "secret_key").exists()


def test_wsgi_app_serves_requests(tmp_path, monkeypatch):
    app = load_wsgi(monkeypatch, tmp_path / "var-lib").app
    assert app.test_client().get("/login").status_code == 200


def test_create_app_reads_the_instance_folder_from_the_environment(tmp_path, monkeypatch):
    from repair_tracker import create_app

    monkeypatch.setenv("REPAIR_TRACKER_INSTANCE", str(tmp_path / "from-env"))
    app = create_app({"TESTING": True, "SECRET_KEY": "k"})
    assert app.instance_path == str(tmp_path / "from-env")
    assert (tmp_path / "from-env" / "repair_tracker.db").exists()


def test_an_explicit_instance_folder_beats_the_environment(tmp_path, monkeypatch):
    from repair_tracker import create_app

    monkeypatch.setenv("REPAIR_TRACKER_INSTANCE", str(tmp_path / "from-env"))
    app = create_app({"TESTING": True, "SECRET_KEY": "k"}, instance_path=str(tmp_path / "given"))
    assert app.instance_path == str(tmp_path / "given")
