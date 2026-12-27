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


def test_dashboard_url_is_accepted_with_an_explicit_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env").write_text(
        "API_KEY=unit-test-key\nBASE_URL=https://polza.ai/dashboard/models/anything\nPROVIDER=test-route\n",
        encoding="utf-8",
    )
    route = config.provider_config()
    assert route.api_key == "unit-test-key"
    assert route.model == config.MODEL
    assert route.extra_body["provider"]["only"] == ["test-route"]


@pytest.mark.parametrize("provider_setting", ["", "PROVIDER=\n", 'PROVIDER="  "\n'])
def test_missing_or_blank_provider_does_not_allow_model_calls(monkeypatch, tmp_path, provider_setting):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.delenv("PROVIDER", raising=False)
    (tmp_path / ".env").write_text("API_KEY=unit-test-key\n" + provider_setting, encoding="utf-8")
    with pytest.raises(ValueError, match="PROVIDER"):
        config.provider_config()


def test_custom_model_and_explicit_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env").write_text(
        "API_KEY=unit-test-key\nMODEL=another/model\nPROVIDER=another/provider\n",
        encoding="utf-8",
    )
    route = config.provider_config()
    assert route.model == "another/model"
    assert route.extra_body["provider"] == {
        "only": ["another/provider"], "order": ["another/provider"], "allow_fallbacks": False,
    }


def test_compass_env_supports_an_ordered_list_of_configured_pairs(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env").write_text(
        "API_KEY=old-key\nMODEL=old/model\nPROVIDER=old/route\n"
        "MODEL_API_KEY=compass-key\nMODEL_API_BASE=https://polza.ai/api/v1\n"
        "MODEL_NAME=primary/model\nMODEL_PROVIDER=primary/route\n"
        "MODEL_FALLBACKS=backup/route|backup/model,primary/route|primary/model\n",
        encoding="utf-8",
    )
    route = config.provider_config()
    assert route.api_key == "compass-key"
    assert [(item.provider, item.model) for item in route.routes] == [
        ("primary/route", "primary/model"),
        ("backup/route", "backup/model"),
    ]


def test_fresh_workspace_keeps_the_legacy_database(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / "hoa.sqlite").write_bytes(b"preserved-old-database")
    cfg = config.Settings(runtime=tmp_path, workspace="review-1")
    assert cfg.db == tmp_path / "workspaces/review-1/hoa.sqlite"
    assert cfg.adk_db == tmp_path / "workspaces/review-1/adk.sqlite"
    assert (tmp_path / "hoa.sqlite").read_bytes() == b"preserved-old-database"
    with pytest.raises(ValueError):
        _ = config.Settings(runtime=tmp_path, workspace="../outside").db
