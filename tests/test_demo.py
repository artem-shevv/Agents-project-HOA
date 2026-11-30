from dotenv import dotenv_values

from hoa.demo import new_workspace


def test_fresh_demo_only_changes_workspace_and_keeps_secrets(tmp_path):
    path = tmp_path / ".env"
    path.write_text("API_KEY=local-test-key\nMANAGER_PASSWORD=test-password\n", encoding="utf-8")
    first = new_workspace(path)
    second = new_workspace(path)
    assert first != second
    assert dotenv_values(path) == {
        "API_KEY": "local-test-key",
        "MANAGER_PASSWORD": "test-password",
        "WORKSPACE_ID": second,
    }
