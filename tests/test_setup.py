import sys

import pytest
from dotenv import dotenv_values

from hoa import setup


def test_first_setup_uses_hidden_input_and_random_secrets(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(setup, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["setup", "--interactive"])
    monkeypatch.setattr(setup.getpass, "getpass", lambda _: "unit-test-not-a-real-api-key")
    setup.main()
    data = dotenv_values(tmp_path / ".env")
    assert data["API_KEY"] == "unit-test-not-a-real-api-key"
    assert len(data["SESSION_SECRET"]) >= 32 and len(data["WORKER_SECRET"]) >= 32
    assert data["MANAGER_PASSWORD"] != data["RESIDENT_PASSWORD"]
    assert data["API_KEY"] not in capsys.readouterr().out


def test_existing_env_is_never_overwritten(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["setup", "--interactive"])
    expected = "API_KEY=an-existing-test-key\n"
    (tmp_path / ".env").write_text(expected, encoding="utf-8")
    setup.main()
    assert (tmp_path / ".env").read_text(encoding="utf-8") == expected


def test_blank_interactive_key_creates_no_file(tmp_path, monkeypatch):
    monkeypatch.setattr(setup, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["setup", "--interactive"])
    monkeypatch.setattr(setup.getpass, "getpass", lambda _: "")
    with pytest.raises(SystemExit):
        setup.main()
    assert not (tmp_path / ".env").exists()
