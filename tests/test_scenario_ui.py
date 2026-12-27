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


def open_section(app, section, tab=None):
    app.radio(key="page").set_value(section).run(timeout=25)
    if tab:
        app.radio(key="section-" + section).set_value(tab).run(timeout=25)
    assert not app.exception


def test_work_details_lead_to_an_editable_scoped_planning_task(ui_server):
    from hoa.workflow import Workflow

    flow = Workflow(ui_server)
    draft = ui_server.draft(
        "H1",
        "manager",
        "ui-work-chain",
        "ticket",
        {"title": "Проверить стояк", "body": "Жилец сообщил о протечке", "zone_id": "Z1"},
    )
    flow.decide(draft["id"], "H1", "manager", True)
    work = flow.work_orders("H1")[0]
    app = manager_app()
    open_section(app, "Работы", "График бригад")
    next(s for s in app.selectbox if s.label == "Нужный специалист").set_value("plumber")
    next(b for b in app.button if b.label == "Сохранить параметры работы").click().run(timeout=25)
    assert not app.exception
    assert ui_server.one("SELECT status FROM work_orders WHERE id=?", (work["id"],))["status"] == "approved"
    assert any("Параметры сохранены" in s.value for s in app.success)
    app.button(key="plan-work-" + work["id"]).click().run(timeout=25)
    assert not app.exception
    assert app.radio(key="page").value == "Помощник"
    assert app.selectbox(key="evaluation_scenario").value == "schedule"
    assert work["job_id"] in app.text_area(key="task-schedule").value
    assert not ui_server.all("SELECT * FROM runs")
    assert not ui_server.all("SELECT * FROM assignments")


def test_ui_approved_schedule_can_be_executed_and_seen_by_resident(ui_server):
    from hoa.workflow import Workflow

    flow = Workflow(ui_server)
    case = flow.create_case(
        "H1", "resident", "ui-full-chain", "Не гаснет свет, прошу согласовать осмотр", "Z2"
    )
    draft = flow.prepare_case(case["id"], "H1", "manager")
    flow.decide(
        draft["id"], "H1", "manager", True, work_spec={"skill": "electrician", "duration": 1, "zone_id": "Z2"}
    )
    work = flow.work_orders("H1")[0]
    plan = Domain(ui_server, "H1").schedule(job_ids=[work["job_id"]])
    schedule = ui_server.draft(
        "H1",
        "manager",
        "ui-full-schedule",
        "schedule",
        {"title": "Осмотр освещения", "body": "График", "validated_plan": plan},
    )
    app = manager_app()
    app.radio(key="page").set_value("Согласование").run(timeout=25)
    app.multiselect(key="items-" + schedule["id"]).set_value([work["job_id"]])
    app.button(key="approve-yes-" + schedule["id"]).click().run(timeout=25)
    assert not app.exception
    assert any("Назначено работ: 1" in s.value for s in app.success)
    app.button(key="decision-next").click().run(timeout=25)
    assert app.radio(key="page").value == "Работы" and not app.exception
    assert app.radio(key="section-Работы").value == "График бригад"
    app.button(key="start-" + work["id"]).click().run(timeout=25)
    next(t for t in app.text_area if t.label == "Результат работ и основание завершения").set_value(
        "Таймер проверен, освещение восстановлено"
    )
    next(b for b in app.button if b.label == "Подтвердить завершение").click().run(timeout=25)
    assert not app.exception
    assert flow.cases("H1", "resident")[0]["status"] == "completed"
    assert flow.calendar("H1")["assignments"][0]["status"] == "completed"
    open_section(app, "Работы", "Планы")
    assert not app.exception
    assert any("Таймер проверен" in str(d.value) for d in app.dataframe)
    resident = AppTest.from_file(str(ROOT / "src/hoa/ui.py")).run(timeout=25)
    next(b for b in resident.button if b.label == "Войти как житель").click().run(timeout=25)
    assert not resident.exception
    open_section(resident, "Уведомления")
    assert any("Работы завершены" in h.value for h in resident.subheader)


def test_ui_can_add_cleanup_crew_with_real_persisted_shift(ui_server):
    from hoa.workflow import Workflow

    app = manager_app()
    open_section(app, "Работы", "График бригад")
    next(t for t in app.text_input if t.label == "Название бригады").set_value("Бригада уборки двора")
    next(b for b in app.button if b.label == "Сохранить бригаду и смены").click().run(timeout=25)
    assert not app.exception
    crew = Workflow(ui_server).crews("H1")[-1]
    assert crew["skill"] == "cleaner" and crew["available"] == [[0, 8]]
    assert any("Бригада и смены сохранены" in s.value for s in app.success)
    assert not ui_server.all("SELECT * FROM runs")


def test_five_workspaces_show_data_and_editable_agent_task(ui_server):
    app = manager_app()
    assert app.radio(key="page").value == "Главная"
    assert app.radio(key="page").options == [
        "Главная",
        "Помощник",
        "Работы",
        "Документы",
        "Согласование",
        "Справка",
    ]
    open_section(app, "Помощник")
    for scenario in SCENARIOS:
        app.selectbox(key="evaluation_scenario").set_value(scenario).run(timeout=25)
        assert not app.exception, scenario
        assert len(app.dataframe) >= 1, scenario
        assert app.text_area(key="task-" + scenario).value == ""
        assert any(b.label == "Отправить агенту" for b in app.button)
        assert not any("mermaid\n" in m.value for m in app.markdown)
        assert not app.get("code")
        app.selectbox(key="example-" + scenario).set_value(QUICK_QUESTIONS[scenario][1][0]).run(timeout=25)
        assert app.text_area(key="task-" + scenario).value == QUICK_QUESTIONS[scenario][1][1]
        assert not app.exception
    assert not ui_server.all("SELECT * FROM runs")
    assert not ui_server.all("SELECT * FROM drafts")
    assert not ui_server.all("SELECT * FROM assignments")
    open_section(app, "Справка")
    app.radio(key="help-section").set_value("Схемы задач").run(timeout=25)
    assert sum("mermaid\n" in m.value for m in app.markdown) == 1


def test_help_displays_whole_demo_and_real_adk_tool_without_persisting_work(ui_server):
    app = manager_app()
    open_section(app, "Справка")
    app.radio(key="help-section").set_value("Демонстрация").run(timeout=25)
    code = [element.proto.code_text for element in app.get("code")]
    assert len(code) == 1
    assert all(
        name in code[0] for name in ("embedding_text", "document_payload", "qdrant_filter", "query_points")
    )
    assert not app.expander
    topic = next(box for box in app.selectbox if box.label == "Что посмотреть")
    topic.set_value("Планирование CP-SAT").run(timeout=25)
    assert any("solver.solve(model)" in element.proto.code_text for element in app.get("code"))
    assert not app.expander
    next(box for box in app.selectbox if box.label == "Что посмотреть").set_value("Инструменты агента").run(
        timeout=25
    )
    app.number_input(key="adk-deadline").set_value(1)
    next(b for b in app.button if b.label == "Вызвать инструмент через ADK").click().run(timeout=25)
    assert not app.exception
    result = app.session_state["adk-boundary-preview-result"]["result"]
    assert result["status"] == "INFEASIBLE"
    assert not ui_server.all("SELECT * FROM runs")
    assert not ui_server.all("SELECT * FROM assignments")
    app.radio(key="help-section").set_value("Стек разработки").run(timeout=25)
    assert any(
        "OpenAI Python SDK" in element.value and "aiosqlite" in element.value for element in app.markdown
    )


def test_ui_approves_only_selected_work_and_hides_legacy_budget(ui_server):
    store = ui_server
    plan = Domain(store, "H1").schedule()
    draft = store.draft(
        "H1",
        "manager",
        "ui-schedule",
        "schedule",
        {"title": "График", "body": "План", "validated_plan": plan},
    )
    budget = store.draft("H1", "manager", "ui-budget", "budget", {"title": "Архив бюджета", "body": "План"})
    neighbour = store.draft(
        "H1", "manager", "ui-neighbour", "notice", {"title": "Уведомление", "body": "Осмотр подвала"}
    )
    app = manager_app()
    app.radio(key="page").set_value("Согласование").run(timeout=25)
    assert not app.exception
    assert app.multiselect(key="items-" + draft["id"]).value == []
    assert not any(b.key == "approve-yes-" + budget["id"] for b in app.button)
    first_job = min(plan["schedule"], key=lambda row: row["start"])["job"]
    app.multiselect(key="items-" + draft["id"]).set_value([first_job])
    app.button(key="approve-yes-" + draft["id"]).click().run(timeout=25)
    assert not app.exception
    assert store.one("SELECT status FROM drafts WHERE id=?", (draft["id"],))["status"] == "partial"
    assert store.one("SELECT status FROM drafts WHERE id=?", (neighbour["id"],))["status"] == "pending"
    assert len(store.all("SELECT * FROM publications")) == 1
    assert store.one("SELECT job_id FROM assignments")["job_id"] == first_job


def test_existing_running_check_does_not_block_workspace_navigation(ui_server):
    with ui_server.connection() as db:
        db.execute("INSERT INTO sessions VALUES('active-evaluation','manager','Проверка · Потребление',0)")
    ui_server.enqueue(
        "manager", "active-evaluation", "Проверь потребление", "active-eval-123", scenario="consumption"
    )
    app = manager_app()
    open_section(app, "Помощник")
    assert not any(b.label == "Показать ход выполнения" for b in app.button)
    app.selectbox(key="past-consumption").set_value("active-evaluation").run(timeout=25)
    app.button(key="open-past-consumption").click().run(timeout=25)
    assert any(b.label == "Показать ход выполнения" for b in app.button)
    app.selectbox(key="evaluation_scenario").set_value("quotes").run(timeout=25)
    assert not app.exception
    assert app.text_area(key="task-quotes")


def test_old_completed_checks_do_not_appear_until_explicitly_opened(ui_server):
    with ui_server.connection() as db:
        db.execute("INSERT INTO sessions VALUES('past-check','manager','Проверка · Потребление',0)")
    run = ui_server.enqueue("manager", "past-check", "Старый вопрос", "old-check-123", scenario="consumption")
    ui_server.finish(run, "ПРЕЖНИЙ РЕЗУЛЬТАТ")
    ui_server.event(run, "final", {"text": "ПРЕЖНИЙ РЕЗУЛЬТАТ", "status": "done"})
    app = manager_app()
    open_section(app, "Помощник")
    assert not any("ПРЕЖНИЙ РЕЗУЛЬТАТ" in m.value for m in app.markdown)
    app.selectbox(key="past-consumption").set_value("past-check").run(timeout=25)
    app.button(key="open-past-consumption").click().run(timeout=25)
    assert any("ПРЕЖНИЙ РЕЗУЛЬТАТ" in m.value for m in app.markdown)
    assert sum("mermaid\n" in m.value for m in app.markdown) == 1


def test_document_search_shows_only_ranked_matches_until_reset(ui_server, monkeypatch):
    matched = [
        {"source_id": "D-OUTAGE", "text": "Фрагмент об отключении воды"},
        {"source_id": "D-INSPECTION", "text": "Фрагмент об осмотре подвала"},
    ]

    def query(self, house, text, *args):
        assert house == "H1"
        return {"results": [] if text == "другой запрос" else matched, "message": "Совпадений нет"}

    monkeypatch.setattr(NoModelSearch, "query", query, raising=False)
    app = manager_app()
    open_section(app, "Документы", "Поиск")
    filter_input = next(t for t in app.text_input if t.label == "Фильтр по названию")
    filter_input.set_value("название вне результатов").run(timeout=25)

    def submit(text):
        next(t for t in app.text_input if t.label == "Что найти?").set_value(text)
        next(b for b in app.button if b.label == "Найти документы").click().run(timeout=25)
        assert not app.exception

    submit("осмотр и отключение")
    assert [item.label for item in app.expander if item.label != "Фильтры по работе и дате"] == [
        "Уведомление об отключении холодной воды",
        "Акт осмотра освещения подвала",
    ]
    assert any("Найдено документов: 2" in text.value for text in app.markdown)
    assert any(text.value == matched[0]["text"] for text in app.text)
    assert not any(t.label == "Фильтр по названию" for t in app.text_input)

    submit("другой запрос")
    assert len(app.expander) == 1
    assert any("Найдено документов: 0" in text.value for text in app.markdown)
    assert any(info.value == "Совпадений нет" for info in app.info)
    next(b for b in app.button if b.label == "Сбросить поиск").click().run(timeout=25)
    assert not app.exception
    assert len(app.expander) > 3


def test_document_module_accepts_pasted_text_without_starting_an_agent(ui_server):
    app = manager_app()
    open_section(app, "Документы", "Добавление")
    assert not app.exception
    next(t for t in app.text_input if t.label == "Название документа").set_value(
        "Акт осмотра контейнерной площадки"
    )
    next(t for t in app.text_area if t.label == "Или вставьте текст документа").set_value(
        "Ветер опрокинул мусорные баки. Требуется уборка."
    )
    next(b for b in app.button if b.label == "Добавить документ").click().run(timeout=25)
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
    open_section(app, "Работы", "Обращения")
    app.button(key="case-graph-" + case["id"]).click().run(timeout=25)
    assert sum("mermaid\n" in m.value for m in app.markdown) == 1
    app.button(key="retry-case-" + case["id"]).click().run(timeout=25)
    assert not app.exception
    assert sum("mermaid\n" in m.value for m in app.markdown) == 0
    assert ui_server.one("SELECT run FROM cases WHERE id=?", (case["id"],))["run"] != run
