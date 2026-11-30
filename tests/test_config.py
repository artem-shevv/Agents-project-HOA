import pytest

from hoa import config


def test_foreign_process_key_is_not_borrowed(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "a-foreign-key-must-not-be-sent")
    with pytest.raises(ValueError, match="API_KEY"):
        config.provider_config()


def test_explicit_blank_local_key_blocks_inherited_key(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env").write_text("API_KEY=\n", encoding="utf-8")
    monkeypatch.setenv("API_KEY", "a-foreign-process-key")
    with pytest.raises(ValueError, match="API_KEY"):
        config.provider_config()


def test_dashboard_url_normalizes_without_changing_model(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env").write_text(
        "API_KEY=unit-test-key\nBASE_URL=https://polza.ai/dashboard/models/anything\n", encoding="utf-8"
    )
    key, options = config.provider_config()
    assert key == "unit-test-key"
    assert options["provider"]["only"] == ["streamlake/fp8"]
    assert options["provider"]["allow_fallbacks"] is False


def test_fresh_workspace_keeps_the_legacy_database(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / "hoa.sqlite").write_bytes(b"preserved-old-database")
    cfg = config.Settings(runtime=tmp_path, workspace="review-1")
    assert cfg.db == tmp_path / "workspaces/review-1/hoa.sqlite"
    assert cfg.adk_db == tmp_path / "workspaces/review-1/adk.sqlite"
    assert (tmp_path / "hoa.sqlite").read_bytes() == b"preserved-old-database"
    with pytest.raises(ValueError):
        _ = config.Settings(runtime=tmp_path, workspace="../outside").db
