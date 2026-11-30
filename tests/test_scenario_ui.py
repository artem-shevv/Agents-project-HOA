"""Run the actual Streamlit script against an isolated API; no generative calls."""

import socket
import threading
import time

import pytest
import uvicorn
from streamlit.testing.v1 import AppTest

from hoa.api import create_app
from hoa.config import ROOT, Settings
from hoa.domain import Domain
from hoa.scenarios import QUICK_QUESTIONS, SCENARIOS


class NoModelSearch:
    def prepare(self):
        pass

    def index_document(self, doc):
        pass


@pytest.fixture
def ui_server(tmp_path, dataset, monkeypatch):
    monkeypatch.setattr("hoa.api.env", lambda name, default="": "true" if name == "DEMO_MODE" else default)
    settings = Settings(
        runtime=tmp_path / "runtime", dataset=dataset, secret="s" * 40, worker_secret="w" * 40
    )
    app = create_app(settings, NoModelSearch())
    store = app.state.store
    store.init()
    with store.connection() as db:
        for name in ["manager", "resident"]:
            db.execute("INSERT INTO users VALUES(?,?,?,?)", (name, "hash", name, "H1"))
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    monkeypatch.setenv("API_URL", f"http://127.0.0.1:{sock.getsockname()[1]}")
    server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started and app.state.runtime_state["ready"]:
                break
            time.sleep(0.025)
        assert server.started
        yield store
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        sock.close()


def manager_app():
    app = AppTest.from_file(str(ROOT / "src/hoa/ui.py")).run(timeout=25)
    next(b for b in app.button if b.label == "Войти как менеджер").click().run(timeout=25)
    assert not app.exception
    return app


def test_eight_workspaces_show_data_and_editable_agent_task(ui_server):
    app = manager_app()
    assert app.radio(key="page").value == "Проверка агента"
    for scenario in SCENARIOS:
        app.radio(key="evaluation_scenario").set_value(scenario).run(timeout=25)
        assert not app.exception, scenario
        assert len(app.dataframe) >= 1, scenario
        assert app.text_area(key="task-" + scenario).value == SCENARIOS[scenario]["prompt"]
        assert any(b.label == "Отправить агенту" for b in app.button)
        assert sum("mermaid\n" in m.value for m in app.markdown) == 1
        app.button(key=f"quick-{scenario}-1").click().run(timeout=25)
        assert app.text_area(key="task-" + scenario).value == QUICK_QUESTIONS[scenario][1][1]
        assert not app.exception
    assert not ui_server.all("SELECT * FROM runs")
    assert not ui_server.all("SELECT * FROM drafts")
    assert not ui_server.all("SELECT * FROM assignments")


def test_ui_approves_selected_article_and_leaves_neighbour_untouched(ui_server):
    store = ui_server
    plan = Domain(store, "H1").budget(155000)
    draft = store.draft(
        "H1", "manager", "ui-budget", "budget", {"title": "Бюджет", "body": "План", "validated_plan": plan}
    )
    neighbour = store.draft(
        "H1", "manager", "ui-neighbour", "notice", {"title": "Уведомление", "body": "Осмотр подвала"}
    )
    app = manager_app()
    app.radio(key="page").set_value("Согласование").run(timeout=25)
    assert not app.exception
    assert app.multiselect(key="items-" + draft["id"]).value == []
    article = plan["selected"][0]["id"]
    app.multiselect(key="items-" + draft["id"]).set_value([article])
    app.button(key="approve-yes-" + draft["id"]).click().run(timeout=25)
    assert not app.exception
    assert store.one("SELECT status FROM drafts WHERE id=?", (draft["id"],))["status"] == "partial"
    assert store.one("SELECT status FROM drafts WHERE id=?", (neighbour["id"],))["status"] == "pending"
    assert len(store.all("SELECT * FROM publications")) == 1


def test_existing_running_check_does_not_block_workspace_navigation(ui_server):
    with ui_server.connection() as db:
        db.execute("INSERT INTO sessions VALUES('active-evaluation','manager','Проверка · Потребление',0)")
    ui_server.enqueue(
        "manager", "active-evaluation", "Проверь потребление", "active-eval-123", scenario="consumption"
    )
    app = manager_app()
    assert not any(b.label == "Показать ход выполнения" for b in app.button)
    app.toggle(key="history-consumption").set_value(True).run(timeout=25)
    app.button(key="open-past-consumption").click().run(timeout=25)
    assert any(b.label == "Показать ход выполнения" for b in app.button)
    app.radio(key="evaluation_scenario").set_value("tariffs").run(timeout=25)
    assert not app.exception
    assert app.text_area(key="task-tariffs")


def test_old_completed_checks_do_not_appear_until_explicitly_opened(ui_server):
    with ui_server.connection() as db:
        db.execute("INSERT INTO sessions VALUES('past-check','manager','Проверка · Потребление',0)")
    run = ui_server.enqueue("manager", "past-check", "Старый вопрос", "old-check-123", scenario="consumption")
    ui_server.finish(run, "ПРЕЖНИЙ РЕЗУЛЬТАТ")
    ui_server.event(run, "final", {"text": "ПРЕЖНИЙ РЕЗУЛЬТАТ", "status": "done"})
    app = manager_app()
    assert not any("ПРЕЖНИЙ РЕЗУЛЬТАТ" in m.value for m in app.markdown)
    app.toggle(key="history-consumption").set_value(True).run(timeout=25)
    app.button(key="open-past-consumption").click().run(timeout=25)
    assert any("ПРЕЖНИЙ РЕЗУЛЬТАТ" in m.value for m in app.markdown)
    assert sum("mermaid\n" in m.value for m in app.markdown) == 2


def test_document_module_accepts_pasted_text_without_starting_an_agent(ui_server):
    app = manager_app()
    app.radio(key="page").set_value("Добавить документы").run(timeout=25)
    assert not app.exception
    next(t for t in app.text_input if t.label == "Название документа").set_value(
        "Акт осмотра контейнерной площадки"
    )
    next(t for t in app.text_area if t.label == "Или вставьте текст документа").set_value(
        "Ветер опрокинул мусорные баки. Требуется уборка."
    )
    next(b for b in app.button if b.label == "Добавить и обновить поиск").click().run(timeout=25)
    assert not app.exception
    assert any("Документ доступен" in s.value for s in app.success)
    assert not ui_server.all("SELECT * FROM runs")


def test_retry_clears_previous_execution_graph(ui_server):
    from hoa.workflow import Workflow

    with ui_server.connection() as db:
        db.execute("INSERT INTO sessions VALUES('retry-ui','resident','Обращение',0)")
    run = ui_server.enqueue("resident", "retry-ui", "Мусорные баки упали от ветра", "retry-ui-123", "notice")
    case = Workflow(ui_server).create_case("H1", "resident", run, "Мусорные баки упали от ветра")
    ui_server.finish(run, "", "failed", "old missing evidence")
    ui_server.event(run, "error", {"message": "old missing evidence"})
    app = manager_app()
    app.radio(key="page").set_value("Обращения и работы").run(timeout=25)
    app.button(key="case-graph-" + case["id"]).click().run(timeout=25)
    assert sum("mermaid\n" in m.value for m in app.markdown) == 1
    app.button(key="retry-case-" + case["id"]).click().run(timeout=25)
    assert not app.exception
    assert sum("mermaid\n" in m.value for m in app.markdown) == 0
    assert ui_server.one("SELECT run FROM cases WHERE id=?", (case["id"],))["run"] != run
