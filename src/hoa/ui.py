"""Streamlit portal. Every business transition is validated by the API."""

from __future__ import annotations

import json
import os
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock_time

import altair as alt
import httpx
import pandas as pd
import streamlit as st

from hoa.document_ui import render as document_workspace
from hoa.document_ui import search_form, work_choices
from hoa.presentation import DOC_NAMES, FIELDS, KINDS, STATUS, document_text, readable, value
from hoa.scenario_graphs import execution_graph
from hoa.scenario_ui import render as scenario_workspace
from hoa.technical_ui import search_code
from hoa.toolbox import render_tools

API = os.getenv("API_URL", "http://localhost:8000")
st.set_page_config(page_title="Тихий двор · ТСЖ", page_icon="🏡", layout="wide")
st.markdown(
    """<style>
.stApp {background:#f5f7fa;color:#1c2c3c}
[data-testid="stToolbar"] {display:none}
[data-testid="stSidebar"] {background:white;border-right:1px solid #e3e9ef}
.block-container {padding-top:2rem;max-width:1380px}
h1,h2,h3 {letter-spacing:-.03em;color:#122b40}
[data-testid="stMetric"],[data-testid="stChatMessage"] {background:white;border:1px solid #e3e9ef;border-radius:14px;padding:16px}
</style>""",
    unsafe_allow_html=True,
)


def api(method, path, body=None, *, raw=False, data=None, files=None):
    token = st.session_state.get("token")
    try:
        with httpx.Client(timeout=35) as client:
            response = client.request(
                method,
                API + path,
                json=body,
                data=data,
                files=files,
                headers={"Authorization": "Bearer " + token} if token else {},
            )
        if response.status_code == 401 and path not in {"/auth/login", "/auth/demo"}:
            st.session_state.pop("token", None)
            st.rerun()
        if not response.is_success:
            try:
                detail = response.json().get("detail", "Не удалось выполнить запрос")
            except ValueError:
                detail = "Сервис не смог обработать запрос. Обновите страницу или повторите позже."
            st.error(detail if isinstance(detail, str) else "Проверьте введённые данные")
            return None
        return response.content if raw else response.json()
    except httpx.HTTPError:
        st.error("Нет соединения с сервисом. Дождитесь запуска и обновите страницу.")
        return None


def go(page, **state):
    st.session_state.update(navigate_to=page, **state)
    st.rerun()


def ask(text):
    go("Помощник", pending_prompt=text)


def plan_work(work=None):
    text = (
        f'Подбери время для работы «{work["title"]}». В plan_maintenance передай job_ids=["{work["job_id"]}"]. '
        if work
        else "Подбери график всех готовых неназначенных работ, включая одобренные обращения жильцов. "
    )
    go(
        "Проверка агента",
        pending_scenario={
            "scenario": "schedule",
            "text": text
            + "Учти смены, занятость и зависимости. Сохрани черновик для утверждения менеджером. Если невозможно — объясни причины.",
        },
    )


def table(rows, columns=None):
    if not rows:
        st.caption("Пока нет записей")
        return
    keys = columns or [k for k in rows[0] if k not in {"id", "house_id", "kind", "source_id"}]
    data = [{FIELDS.get(k, k): value(r.get(k), NAMES) for k in keys} for r in rows]
    frame = pd.DataFrame(data)
    for column in frame.columns:
        if frame[column].map(type).nunique() > 1:
            frame[column] = frame[column].astype(str)
    st.dataframe(frame, hide_index=True, width="stretch")


def sources(ids, label="Основания"):
    if ids:
        st.caption(label + ": " + ", ".join(NAMES.get(s, DOC_NAMES.get(s, "Документ дома")) for s in ids))


def download(id, token):
    with httpx.Client(timeout=30) as client:
        response = client.get(API + f"/documents/{id}/download", headers={"Authorization": "Bearer " + token})
        response.raise_for_status()
        return response.content


def plan_view(plan):
    if plan.get("status"):
        st.info(STATUS.get(plan["status"], plan["status"]))
    if "schedule" in plan:
        table(
            plan["schedule"],
            ["title", "crew", "starts_at", "ends_at"]
            + (["item_review"] if any("item_review" in r for r in plan["schedule"]) else []),
        )
        st.caption(
            "Учитываются квалификация, смены, занятость, поставки и порядок работ. Назначение появится в календаре после утверждения."
        )
    if "selected" in plan:
        a, b, c = st.columns(3)
        a.metric("Лимит", f"{plan['limit_rub']:,} ₽")
        b.metric("Расходы", f"{plan['total_rub']:,} ₽")
        c.metric("Остаток", f"{plan['remaining_rub']:,} ₽")
        table(
            plan["selected"],
            ["title", "cost_rub", "mandatory"]
            + (["item_review"] if any("item_review" in r for r in plan["selected"]) else []),
        )
        if plan.get("deferred"):
            st.write("Отложенные расходы")
            table(plan["deferred"], ["title", "cost_rub"])
    if plan.get("shortfall_rub"):
        st.error(
            f"Обязательных расходов на {plan['mandatory_rub']:,} ₽. Не хватает {plan['shortfall_rub']:,} ₽."
        )
    if plan.get("note"):
        st.caption(readable(plan["note"], NAMES))


TOOLS = {
    "get_house_context": "Проверка данных дома",
    "search_documents": "Поиск документов по смыслу",
    "read_document": "Чтение первоисточника",
    "analyze_consumption": "Сравнение потребления",
    "find_incidents": "Проверка осмотров и отключений",
    "check_tariffs": "Проверка применимости тарифов",
    "compare_contractor_quotes": "Сопоставление смет с техническим заданием",
    "plan_maintenance": "Подбор бригад и времени работ",
    "calculate_budget": "Расчёт бюджета",
    "check_meeting_decisions": "Проверка исполнения решений собрания",
    "prepare_action": "Подготовка черновика с основаниями",
}


def tool_result(event):
    tool, result = event["tool"], event["result"]
    st.markdown("**" + TOOLS.get(tool, "Проверка данных") + "**")
    if result.get("error"):
        st.warning(readable(result["error"], NAMES))
    elif tool in {"plan_maintenance", "calculate_budget"}:
        plan_view(result)
    elif tool == "analyze_consumption":
        table(result["zones"], ["zone", "quantity", "baseline", "change_percent", "data_status"])
        st.caption(result["method"])
        st.caption(result["limitation"])
    elif tool == "compare_contractor_quotes":
        table(
            result["quotes"],
            [
                "contractor",
                "labor_rub",
                "materials_rub",
                "total_rub",
                "warranty_months",
                "days",
                "eligible",
                "issues",
            ],
        )
    elif tool == "check_tariffs":
        st.write("Применимые документы")
        table(
            result["applicable"], ["title", "effective_from", "kopecks_per_unit", "estimate_known_zones_rub"]
        )
        st.write("Исключённые документы и причины")
        table(result["excluded"], ["title", "exclusion_reasons"])
        st.caption(readable(result["forecast"], NAMES))
    elif tool == "find_incidents":
        table(result["incidents"], ["title", "zone_id", "status", "evidence"])
        if result.get("cases"):
            st.write("Обращения и текущий ход работ")
            table(result["cases"], ["text", "zone_id", "status"])
    elif tool == "check_meeting_decisions":
        table(result["decisions"], ["title", "due", "due_state", "evidence_status", "completion_doc"])
    elif tool == "read_document":
        st.text(document_text(result, NAMES))
    elif tool == "search_documents":
        if details := result.get("search"):
            st.caption(
                ("По смыслу и параметрам" if details["mode"] == "vector_and_filters" else "Только параметры")
                + (
                    " · Работа: " + NAMES.get(details["work_id"], details["work_id"])
                    if details["work_id"]
                    else ""
                )
                + (
                    f" · Дата от {details['date_from'] or '—'} до {details['date_to'] or '—'}"
                    if details["date_from"] or details["date_to"]
                    else ""
                )
            )
        if not result.get("results"):
            st.info(result.get("message", "Подходящие документы по запросу не найдены"))
        for hit in result.get("results", []):
            st.write(NAMES.get(hit["source_id"], hit["title"]))
            facts = []
            if hit.get("document_date"):
                facts.append("Дата: " + value(hit["document_date"]))
            if hit.get("work_ids"):
                facts.append("Работы: " + ", ".join(NAMES.get(id, id) for id in hit["work_ids"]))
            if hit.get("score") is not None:
                facts.append(f"Сходство: {hit['score']:.3f}")
            if facts:
                st.caption(" · ".join(facts))
            st.text(readable(hit["text"], NAMES))
    elif tool == "get_house_context":
        st.write("Данные и документы дома загружены. Дата расчёта: " + result["as_of"])
    elif tool == "prepare_action":
        if result.get("evidence_status") == "unverified_report":
            st.warning(result.get("message", "Черновик по сообщению; факт требует проверки"))
        else:
            st.write(result.get("message", "Черновик сохранён"))
    sources(event.get("sources", []), "Просмотренные источники")


def watch(id):
    cursor, pending_id = 0, 0
    started = time.monotonic()
    progress_box, answer_box, detail_box = st.container(), st.container(), st.container()
    log = []
    with progress_box, st.status("Обращение в очереди…", expanded=True) as status:
        while time.monotonic() - started < 410:
            try:
                with (
                    httpx.Client(timeout=httpx.Timeout(15, read=20)) as c,
                    c.stream(
                        "GET",
                        API + f"/runs/{id}/events",
                        headers={
                            "Authorization": "Bearer " + st.session_state.token,
                            "Last-Event-ID": str(cursor),
                        },
                    ) as response,
                ):
                    if response.status_code != 200:
                        st.error("Не удалось получить ход проверки. Обновите страницу.")
                        return
                    kind = ""
                    for line in response.iter_lines():
                        if line.startswith("id: "):
                            pending_id = int(line[4:])
                        elif line.startswith("event: "):
                            kind = line[7:]
                        elif line.startswith("data: "):
                            data = json.loads(line[6:])
                            cursor = pending_id
                            if kind == "tool_start":
                                label = TOOLS.get(data["tool"], "Проверка данных")
                                status.update(label=label)
                                st.write("✓ " + label)
                            elif kind == "tool_result":
                                log.append(data)
                            elif kind == "draft":
                                st.info("Документ готов к проверке менеджером в разделе «Согласование».")
                            elif kind == "status":
                                status.update(label=data["message"])
                            elif kind == "end":
                                done = data["status"] in {"done", "refused"}
                                status.update(
                                    label="Проверка завершена" if done else "Нужна повторная проверка",
                                    state="complete" if done else "error",
                                    expanded=False,
                                )
                                if data.get("answer"):
                                    answer_box.markdown(readable(data["answer"], NAMES))
                                if data.get("error"):
                                    answer_box.error(data["error"])
                                if log:
                                    with detail_box.expander("Что проверено и на чём основан ответ"):
                                        for event in log:
                                            tool_result(event)
                                return
            except (httpx.HTTPError, ValueError):
                status.update(label="Восстанавливаю соединение с сохранённого шага…")
                time.sleep(1)
        status.update(label="Обработка продолжается. Можно обновить страницу.", state="error")


def login():
    st.title("🏡 Тихий двор")
    st.write("Помощник по управлению домом: обращения, документы, расходы и ремонтные бригады.")
    config = api("GET", "/public-config") or {}
    if config.get("demo_login"):
        st.subheader("Посмотреть возможности")
        a, b = st.columns(2)
        for column, role, title, description in [
            (a, "resident", "Войти как житель", "Отправить обращение, увидеть его этапы и уведомления дома"),
            (
                b,
                "manager",
                "Войти как менеджер",
                "Проверить документы, согласовать бюджет и назначить бригады",
            ),
        ]:
            with column, st.container(border=True):
                st.write(description)
                if st.button(title, type="primary", width="stretch"):
                    result = api("POST", "/auth/demo", {"role": role})
                    if result:
                        st.session_state.update(token=result["token"], user=result["user"])
                        st.rerun()
    with st.expander("Вход по логину и паролю"):
        with st.form("login"):
            username = st.text_input("Пользователь")
            password = st.text_input("Пароль", type="password")
            if st.form_submit_button("Войти"):
                result = api("POST", "/auth/login", {"username": username, "password": password})
                if result:
                    st.session_state.update(token=result["token"], user=result["user"])
                    st.rerun()


def reminders(items):
    if not items:
        st.success("Нет документов, ожидающих решения.")
    for item in items:
        with st.container(border=True):
            st.markdown("**" + readable(item["title"], NAMES) + "**")
            st.write(f"До {value(item['due_date'])} · {STATUS.get(item['status'], item['status'])}")
            if item["reason"]:
                st.write("Причина возврата: " + item["reason"])
            a, b = st.columns(2)
            if item["status"] == "needs_schedule":
                if item.get("needs_details"):
                    if a.button("Указать специалиста и длительность", key="details-" + item["id"]):
                        go("График бригад")
                elif a.button("Подобрать бригаду и время", key="plan-" + item["id"]):
                    plan_work()
            else:
                if a.button("Открыть на согласование", key="open-" + item["id"]):
                    if item["status"] == "needs_revision":
                        if not api("POST", f"/drafts/{item['draft']}/reopen"):
                            st.stop()
                    go("Согласование")
                if b.button("Доработать с ассистентом", key="revise-" + item["id"]):
                    ask(item["suggested_prompt"])


if "token" not in st.session_state:
    login()
    st.stop()
USER = api("GET", "/auth/me")
if not USER:
    st.stop()
MANAGER = USER["role"] == "manager"
workspace_id = (api("GET", "/public-config") or {}).get("workspace_id")
if st.session_state.get("workspace_id") != workspace_id:
    for key in list(st.session_state):
        if key.startswith(("run-picker-", "follow-run-", "history-")) or key in {
            "review_sessions",
            "session_id",
            "semantic_result",
            "solver-preview",
            "document_probe",
            "document_upload_result",
            "pending_prompt",
        }:
            st.session_state.pop(key, None)
    st.session_state.workspace_id = workspace_id
NAMES = api("GET", "/catalog")
NAMES = NAMES or {}
with st.sidebar:
    st.title("🏡 Тихий двор")
    st.caption("Личный кабинет менеджера" if MANAGER else "Личный кабинет жильца")
    pages = (
        [
            "Проверка агента",
            "Инструменты агента",
            "Обзор",
            "Помощник",
            "Обращения и работы",
            "График бригад",
            "Документы",
            "Добавить документы",
            "Согласование",
            "Планы",
        ]
        if MANAGER
        else ["Уведомления", "Мои обращения"]
    )
    if "navigate_to" in st.session_state:
        st.session_state.page = st.session_state.pop("navigate_to")
    if st.session_state.get("page") not in pages:
        st.session_state.page = pages[0]
    page = st.radio("Разделы", pages, key="page")
    if st.button("Сменить пользователя", width="stretch"):
        st.session_state.clear()
        st.rerun()
    health = api("GET", "/health") or {}
    st.caption("🟢 Сервис готов" if health.get("ready") else "🟡 Подготавливается поиск документов")

if page == "Проверка агента":
    scenario_workspace(api, NAMES, table, tool_result, watch, TOOLS, health.get("ready", False), go)

elif page == "Инструменты агента":
    st.title("Function tools агента")
    render_tools()

elif page == "Добавить документы":
    document_workspace(api, NAMES, tool_result)

elif page == "Обзор":
    data = api("GET", "/overview")
    if not data:
        st.stop()
    st.title("Что требует внимания")
    st.caption(f"Дата расчёта: {data['as_of']} · {data['house'][0]['address']}")
    a, b, c = st.columns(3)
    a.metric("На согласовании", data["pending_drafts"])
    b.metric("Незавершённые задачи", len(data["obligations"]))
    c.metric(
        "Подъезды с ростом потребления", sum(z["flag"] == "investigate" for z in data["consumption"]["zones"])
    )
    st.subheader("Задачи и сроки")
    reminders(data["obligations"])
    left, right = st.columns(2)
    with left:
        st.subheader("Общедомовое потребление")
        readings = api("GET", "/records/reading") or []
        if readings:
            df = pd.DataFrame(readings)
            df["Подъезд"] = df["zone_id"].map(lambda x: NAMES.get(x, x))
            st.line_chart(df.pivot(index="period", columns="Подъезд", values="quantity"), height=230)
        if st.button("Разобрать рост потребления"):
            ask(
                "Почему выросло общедомовое потребление во втором подъезде? Проверь осмотры и предложи следующий шаг."
            )
    with right:
        st.subheader("Отключения и события дома")
        for incident in data["incidents"]["incidents"]:
            st.markdown("**" + incident["title"] + "**")
            st.caption(NAMES.get(incident["zone_id"], "Весь дом"))
            st.write(incident["evidence"])
    st.subheader("С чем поможет ассистент")
    if st.button("Сравнить подрядчиков"):
        ask("Сравни предложения на замену крана с техническим заданием.")

elif page == "Помощник":
    st.title("Помощник менеджера")
    st.caption("Опишите задачу. Ассистент покажет проверенные данные, основания и следующий шаг.")
    sessions = api("GET", "/sessions") or []
    ids = [s["id"] for s in sessions]
    if st.session_state.get("session_id") not in ids:
        st.session_state.session_id = ids[0] if ids else None
    a, b = st.columns([4, 1])
    if ids:
        titles = {s["id"]: readable(s["title"], NAMES) for s in sessions}
        st.session_state.session_id = a.selectbox(
            "Диалог", ids, index=ids.index(st.session_state.session_id), format_func=lambda x: titles[x]
        )
    if b.button("Новый диалог"):
        result = api("POST", "/sessions", {"title": "Новый диалог"})
        if result:
            st.session_state.session_id = result["id"]
            st.rerun()
    history = (
        api("GET", f"/sessions/{st.session_state.session_id}/runs") if st.session_state.session_id else []
    )
    for run in history or []:
        with st.chat_message("user"):
            st.write(readable(run["prompt"], NAMES))
        with st.chat_message("assistant"):
            if run["answer"]:
                st.markdown(readable(run["answer"], NAMES))
                if st.button("Показать основания и ход проверки", key="trace-" + run["id"]):
                    for event in api("GET", f"/runs/{run['id']}/trace") or []:
                        if event["type"] == "tool_result":
                            tool_result(event["data"])
            elif run["status"] in {"queued", "running"}:
                watch(run["id"])
            else:
                st.error(run["error"] or "Запрос не завершён")
                if st.button("Показать выполненные проверки", key="failed-trace-" + run["id"]):
                    for event in api("GET", f"/runs/{run['id']}/trace") or []:
                        if event["type"] == "tool_result":
                            tool_result(event["data"])
    prompt = st.chat_input(
        "Например: составь график работ по одобренным заявкам", disabled=not health.get("ready")
    )
    pending = st.session_state.pop("pending_prompt", None)
    if prompt or pending:
        text = pending or prompt
        if not st.session_state.session_id:
            result = api("POST", "/sessions", {"title": text[:70]})
            if not result:
                st.stop()
            st.session_state.session_id = result["id"]
        if api(
            "POST",
            "/runs",
            {"session_id": st.session_state.session_id, "text": text, "nonce": uuid.uuid4().hex},
        ):
            st.rerun()

elif page == "Документы":
    st.title("Документы дома")
    if st.button("Добавить документ в поиск"):
        go("Добавить документы")
    st.subheader("Найти по смыслу, работе или дате")
    search_code()
    submitted = search_form("semantic", work_choices(api), label="Найти документы")
    if submitted:
        with st.spinner("Ищу в Qdrant…"):
            result = api("POST", "/documents/search", submitted)
        if result:
            st.session_state.semantic_result = result
    docs = api("GET", "/documents") or []
    if result := st.session_state.get("semantic_result"):
        tool_result({"tool": "search_documents", "result": result})
        seen = {hit["source_id"] for hit in result["results"]}
        if st.button("Показать все документы"):
            st.session_state.pop("semantic_result", None)
            st.rerun()
        docs = [d for d in docs if d["id"] in seen]
    st.divider()
    st.subheader("Перечень документов")
    phrase = st.text_input("Фильтр по названию", placeholder="Например: тариф, смета, протокол")
    for doc in docs:
        title = NAMES.get(doc["id"], doc["title"])
        if phrase and phrase.casefold() not in title.casefold():
            continue
        with st.expander(title):
            st.caption("Статус: " + STATUS.get(doc["status"], doc["status"]))
            st.text(document_text(doc, NAMES))
            st.download_button(
                "Скачать документ",
                lambda id=doc["id"], token=st.session_state.token: download(id, token),
                file_name=title + "." + doc["file"].rsplit(".", 1)[1],
                key="dl-" + doc["id"],
            )

elif page in {"Обращения и работы", "Мои обращения"}:
    st.title("Обращения жильцов" if MANAGER else "Мои обращения")
    st.caption("Обращение → проверка → согласование менеджером → назначение бригады → выполнение")
    with st.expander("Отправить обращение", expanded=not MANAGER):
        with st.form("notice"):
            zone = st.selectbox(
                "Где нужна помощь?",
                ["all", "Z1", "Z2", "Z3"],
                format_func=lambda x: STATUS.get(x, NAMES.get(x, x)),
            )
            text = st.text_area(
                "Что произошло?", placeholder="Опишите место, проблему и когда вы её заметили", max_chars=2000
            )
            if st.form_submit_button("Отправить", type="primary", disabled=not health.get("ready")):
                result = api("POST", "/notices", {"text": text, "zone_id": zone, "nonce": uuid.uuid4().hex})
                if result:
                    st.success(
                        "Обращение принято. Его проверит ассистент, решение о работах примет менеджер."
                    )
    if st.button("Обновить статусы"):
        st.rerun()
    for case in api("GET", "/cases") or []:
        with st.container(border=True):
            st.markdown("**" + case["text"] + "**")
            st.caption(NAMES.get(case["zone_id"], "Весь дом"))
            st.write(STATUS.get(case["status"], case["status"]))
            stages = {
                "checking": 1,
                "needs_review": 1,
                "awaiting_approval": 2,
                "revision_required": 2,
                "approved": 3,
                "scheduled": 4,
                "in_progress": 5,
                "completed": 6,
            }
            st.progress(stages.get(case["status"], 0) / 6)
            agent = case.get("agent") or {}
            if (agent.get("status") == "failed" or case["status"] == "needs_review") and not case.get("work"):
                if st.button("Повторить проверку обращения", key="retry-case-" + case["id"]):
                    if api("POST", f"/cases/{case['id']}/retry"):
                        st.rerun()
            with st.expander("Граф и шаги проверки обращения"):
                if st.button("Показать граф обращения", key="case-graph-" + case["id"]):
                    events = api("GET", f"/cases/{case['id']}/trace")
                    if events is not None:
                        st.session_state.case_trace_view = {
                            "case": case["id"],
                            "run": case["run"],
                            "events": events,
                        }
                trace = st.session_state.get("case_trace_view", {})
                if trace.get("case") == case["id"] and trace.get("run") == case["run"]:
                    st.mermaid_chart(
                        execution_graph(trace["events"], "incidents"),
                        alt="Шаги проверки обращения на схеме с ветвями",
                    )
                    st.caption(
                        "Номера на ветках показывают порядок вызовов. Несколько номеров — повторный поиск или чтение."
                    )
                    for number, event in enumerate(
                        [e for e in trace["events"] if e["type"] == "tool_result"], 1
                    ):
                        st.write(f"Шаг {number}")
                        tool_result(event["data"])
            if agent.get("answer"):
                with st.expander("Ответ и основания проверки"):
                    st.markdown(readable(agent["answer"], NAMES))
            elif agent.get("error"):
                st.warning(
                    "Проверку ассистента не удалось завершить. Менеджер может рассмотреть обращение вручную."
                )
            elif case["resident"] == USER["id"] and st.button(
                "Посмотреть проверку ассистента", key="case-trace-" + case["id"]
            ):
                watch(case["run"])
            work = case.get("work")
            if work:
                st.write("Работа: " + readable(work["title"], NAMES))
                if work.get("starts_at"):
                    st.success(
                        f"{work.get('crew_name', NAMES.get(work['crew'], 'Назначенная бригада'))}: {value(work['starts_at'])} — {value(work['ends_at'])}"
                    )
                else:
                    st.info("Заявка одобрена. Менеджеру нужно уточнить работу и утвердить время выполнения.")
                if work.get("completion_note"):
                    st.write("Результат: " + work["completion_note"])
            if MANAGER:
                if (
                    not work
                    and case["status"] not in {"checking", "out_of_scope"}
                    and st.button("Открыть заявку на согласование", key="case-prepare-" + case["id"])
                ):
                    if api("POST", f"/cases/{case['id']}/prepare-ticket"):
                        go("Согласование")
                if work and st.button("Открыть работу и назначение", key="case-work-" + case["id"]):
                    go("График бригад")

elif page == "График бригад":
    st.title("Смены и работы бригад")
    if message := st.session_state.pop("work_feedback", None):
        st.success(message)
    data = api("GET", "/calendar") or {}
    st.info(
        "1. Укажите параметры работы → 2. Запросите график у агента → 3. Утвердите выбранные работы → 4. Отметьте начало и результат."
    )
    if st.button("Подобрать график всех готовых работ", type="primary"):
        plan_work()
    if st.button("Открыть графики на согласовании"):
        go("Согласование")
    with st.expander("Добавить бригаду и её смены"):
        st.caption(
            "Если нужной специализации нет, добавьте ресурс со сменами. Он станет доступен при согласовании заявки и расчёте графика."
        )
        origin = datetime.fromisoformat(
            data.get("planning_origin", (date.today() + timedelta(days=1)).isoformat() + "T08:00:00+03:00")
        )
        with st.form("add-crew"):
            name = st.text_input("Название бригады", placeholder="Например: Бригада уборки двора")
            crew_skill = st.selectbox(
                "Специализация новой бригады",
                ["cleaner", "electrician", "plumber", "inspector"],
                format_func=lambda x: STATUS[x],
            )
            days = st.multiselect(
                "Дни работы бригады",
                [origin.date() + timedelta(days=i) for i in range(7)],
                default=[origin.date()],
                format_func=lambda d: d.strftime("%d.%m.%Y"),
            )
            beginning = st.time_input("Начало смены, МСК", clock_time(8), step=3600)
            shift_hours = st.number_input("Длительность смены, часов", 1, 12, 8)
            if st.form_submit_button("Сохранить бригаду и смены"):
                shifts = []
                for day in days:
                    begin = datetime.combine(day, beginning).replace(tzinfo=timezone(timedelta(hours=3)))
                    shifts.append(
                        {
                            "starts_at": begin.isoformat(),
                            "ends_at": (begin + timedelta(hours=shift_hours)).isoformat(),
                        }
                    )
                if api("POST", "/crews", {"name": name, "skill": crew_skill, "shifts": shifts}):
                    st.session_state.work_feedback = (
                        "Бригада и смены сохранены. Теперь можно выбрать её специализацию для работы."
                    )
                    st.rerun()
    st.caption(
        "Серые полосы — смены, тёмные — занятость и перерывы, зелёные — утверждённые работы. Время московское."
    )
    crews = {c["id"]: c["name"] for c in data.get("crews", [])}

    def bars(rows, kind):
        return [
            {
                "Бригада": crews.get(r["crew"], r.get("name", "Бригада")),
                "Начало": r["starts_at"][:16],
                "Окончание": r["ends_at"][:16],
                "Работа": readable(r.get("title", kind), NAMES),
            }
            for r in rows
        ]

    def layer(rows, color, size):
        return (
            alt.Chart(pd.DataFrame(rows))
            .mark_bar(color=color, size=size)
            .encode(
                x=alt.X("Начало:T", title="Дата и время", axis=alt.Axis(format="%d.%m %H:%M")),
                x2="Окончание:T",
                y=alt.Y("Бригада:N", title=None, axis=alt.Axis(labelLimit=260)),
                tooltip=[
                    "Бригада",
                    "Работа",
                    alt.Tooltip("Начало:T", format="%d.%m %H:%M"),
                    alt.Tooltip("Окончание:T", format="%d.%m %H:%M"),
                ],
            )
        )

    layers = []
    for rows, color, size, kind in [
        (data.get("shifts", []), "#dfe9ee", 30, "Рабочая смена"),
        (data.get("unavailable", []), "#a1acb4", 28, "Занятость / перерыв"),
        (data.get("assignments", []), "#16766d", 20, "Назначенная работа"),
    ]:
        if rows:
            layers.append(layer(bars(rows, kind), color, size))
    if layers:
        chart = layers[0]
        for another in layers[1:]:
            chart = chart + another
        st.altair_chart(chart.properties(height=max(220, 70 * len(crews))), width="stretch")
    a, b, c = st.tabs(["Смены и доступность", "Назначенные работы", "Ожидают назначения"])
    with a:
        table(data.get("shifts", []), ["name", "skill", "starts_at", "ends_at"])
        if data.get("unavailable"):
            st.write("Занятость и перерывы")
            table(data["unavailable"], ["name", "starts_at", "ends_at"])
    with b:
        table(
            data.get("assignments", []),
            ["title", "crew", "starts_at", "ends_at", "status", "completion_note"],
        )
    with c:
        table(data.get("jobs", []), ["title", "skill", "duration"])
        if st.button("Подобрать график с ассистентом", type="primary"):
            plan_work()
    st.subheader("Работы и их исполнение")
    works = api("GET", "/work-orders") or []
    focus = st.session_state.get("focus_work")
    for work in sorted(works, key=lambda w: w["id"] != focus):
        with st.container(border=True):
            st.markdown("**" + readable(work["title"], NAMES) + "**")
            st.write(
                "Готова к подбору бригады и времени"
                if work["status"] == "approved"
                else STATUS.get(work["status"], work["status"])
            )
            if work["status"] in {"needs_details", "approved"}:
                with st.form("spec-" + work["id"]):
                    skills = sorted({c["skill"] for c in data.get("crews", [])})
                    skill = st.selectbox(
                        "Нужный специалист",
                        skills,
                        index=skills.index(work["skill"]) if work["skill"] in skills else None,
                        placeholder="Выберите специалиста",
                        format_func=lambda s: STATUS[s],
                    )
                    duration = st.number_input("Продолжительность работы, часов", 1, 8, work["duration"])
                    zone = st.selectbox(
                        "Подъезд",
                        ["all", "Z1", "Z2", "Z3"],
                        index=["all", "Z1", "Z2", "Z3"].index(work["zone_id"])
                        if work["zone_id"] in {"all", "Z1", "Z2", "Z3"}
                        else 0,
                        format_func=lambda x: STATUS.get(x, NAMES.get(x, x)),
                    )
                    if st.form_submit_button("Сохранить параметры работы"):
                        if not skill:
                            st.warning("Выберите нужного специалиста")
                        elif api(
                            "POST",
                            f"/work-orders/{work['id']}/details",
                            {"skill": skill, "duration": duration, "zone_id": zone},
                        ):
                            st.session_state.work_feedback = "Параметры сохранены. Работа готова к планированию. Следующий шаг — «Подобрать время для этой работы», затем согласование графика."
                            st.session_state.focus_work = work["id"]
                            st.rerun()
                if work["status"] == "approved":
                    st.caption("Бригада ещё не назначена: требуется расчёт и утверждение графика.")
                    if st.button("Подобрать время для этой работы", key="plan-work-" + work["id"]):
                        plan_work(work)
            elif work["status"] == "scheduled":
                st.write(
                    f"{NAMES.get(work['crew'], 'Бригада')} · {value(work['starts_at'])} — {value(work['ends_at'])}"
                )
                if st.button("Отметить начало работ", key="start-" + work["id"]):
                    if api("POST", f"/work-orders/{work['id']}/status", {"status": "in_progress"}):
                        st.rerun()
            elif work["status"] == "in_progress":
                with st.form("complete-" + work["id"]):
                    note = st.text_area("Результат работ и основание завершения")
                    if st.form_submit_button("Подтвердить завершение"):
                        if api(
                            "POST", f"/work-orders/{work['id']}/status", {"status": "completed", "note": note}
                        ):
                            st.rerun()
            elif work["status"] == "completed":
                st.write(work["completion_note"])

elif page == "Согласование":
    st.title("Документы на согласовании")
    if feedback := st.session_state.pop("decision_feedback", None):
        st.success(feedback)
    if next_step := st.session_state.get("decision_next"):
        if st.button("Следующий шаг: " + next_step["page"], key="decision-next"):
            st.session_state.pop("decision_next", None)
            go(next_step["page"], focus_work=next_step.get("work_id"))
    st.caption(
        "Проверьте основания и расчёт. После отклонения задача останется в напоминаниях со сроком доработки."
    )
    history = st.toggle("Показать ранее рассмотренные документы", value=False)
    drafts = api("GET", "/drafts") or []
    visible = [d for d in drafts if history or d["status"] in {"pending", "partial"}]
    visible.sort(key=lambda d: d["id"] != st.session_state.get("focus_draft"))
    available_skills = sorted({c["skill"] for c in (api("GET", "/calendar") or {}).get("crews", [])})
    if not visible:
        st.info("Нет документов, ожидающих решения. Незавершённые задачи остаются на обзоре.")
    for d in visible:
        p = d["payload"]
        with st.container(border=True):
            st.subheader(readable(p["title"], NAMES))
            st.caption(KINDS[d["kind"]] + " · " + STATUS.get(d["status"], d["status"]))
            if p.get("evidence_status") == "unverified_report":
                st.warning(
                    "Основание — сообщение пользователя. Подтверждающего акта нет; факт требует проверки. Это предложение на согласование."
                )
            if p.get("validated_plan"):
                display_plan = dict(p["validated_plan"])
                rows_key = "schedule" if "schedule" in display_plan else "selected"
                id_key = "job" if rows_key == "schedule" else "id"
                if rows_key in display_plan:
                    display_plan[rows_key] = [
                        {
                            **r,
                            "item_review": "item_approved"
                            if d["status"] == "approved" or r[id_key] in p.get("approved_items", [])
                            else "rejected"
                            if r[id_key] in p.get("rejected_items", [])
                            or (d["status"] == "rejected" and "approved_items" not in p)
                            else "pending",
                        }
                        for r in display_plan[rows_key]
                    ]
                plan_view(display_plan)
            else:
                st.write(readable(p["body"], NAMES))
            sources(p.get("sources", []))
            if (
                d["status"] == "partial"
                and p.get("rejected_items")
                and st.button("Вернуть отклонённые пункты на согласование", key="reopen-items-" + d["id"])
            ):
                if api("POST", f"/drafts/{d['id']}/reopen"):
                    st.rerun()
            if d["status"] in {"pending", "partial"}:
                with st.form("approve-" + d["id"]):
                    spec = None
                    selected_items = None
                    plan = p.get("validated_plan", {})
                    plan_rows = plan.get("schedule", plan.get("selected", []))
                    if plan_rows:
                        item_key = "job" if d["kind"] == "schedule" else "id"
                        reviewed = set(p.get("approved_items", [])) | set(p.get("rejected_items", []))
                        choices = {
                            r[item_key]: readable(r["title"], NAMES)
                            for r in plan_rows
                            if r[item_key] not in reviewed
                        }
                        selected_items = st.multiselect(
                            "Пункты для этого решения",
                            list(choices),
                            format_func=lambda x: choices[x],
                            key="items-" + d["id"],
                            help="Ничего не выбрано заранее. Решение относится только к указанным пунктам.",
                        )
                        st.caption(
                            f"Уже одобрено: {len(p.get('approved_items', []))}. Возвращено: {len(p.get('rejected_items', []))}. Остальные пункты требуют отдельного решения."
                        )
                    if d["kind"] == "ticket":
                        st.write("Параметры для подбора бригады")
                        skill = st.selectbox(
                            "Специализация",
                            available_skills,
                            index=None,
                            placeholder="Выберите специалиста",
                            format_func=lambda x: STATUS[x],
                        )
                        hours = st.number_input("Продолжительность, часов", 1, 8, 1)
                        zones = ["all", "Z1", "Z2", "Z3"]
                        selected = p.get("zone_id", "all")
                        zone = st.selectbox(
                            "Место работ",
                            zones,
                            index=zones.index(selected) if selected in zones else 0,
                            format_func=lambda x: STATUS.get(x, NAMES.get(x, x)),
                        )
                        spec = {"skill": skill, "duration": hours, "zone_id": zone}
                        st.caption(
                            "Если подходящей бригады нет, можно утвердить заявку без специализации и добавить бригаду со сменами в разделе «График бригад»."
                        )
                    reason = st.text_input("Комментарий к решению / что исправить")
                    due = st.date_input("Срок доработки при отклонении", date.today() + timedelta(days=7))
                    a, b = st.columns(2)
                    yes = a.form_submit_button(
                        "Утвердить выбранные пункты" if plan_rows else "Утвердить",
                        type="primary",
                        key="approve-yes-" + d["id"],
                    )
                    no = b.form_submit_button(
                        "Вернуть выбранное на доработку" if plan_rows else "Вернуть на доработку",
                        key="approve-no-" + d["id"],
                    )
                    if yes or no:
                        if plan_rows and not selected_items:
                            st.warning("Выберите пункты, к которым относится решение")
                            result = None
                        else:
                            result = api(
                                "POST",
                                f"/drafts/{d['id']}/decision",
                                {
                                    "approve": bool(yes),
                                    "reason": reason,
                                    "due_date": due.isoformat(),
                                    "work_spec": spec,
                                    "selected_items": selected_items,
                                },
                            )
                        if result:
                            st.session_state.decision_feedback = (
                                (
                                    "Заявка одобрена. Следующий шаг — параметры работы и подбор графика."
                                    if d["kind"] == "ticket"
                                    else f"Назначено работ: {result.get('assigned_count', 0)}. Бригады и время сохранены в календаре."
                                    if d["kind"] == "schedule"
                                    else "Уведомление опубликовано в кабинетах жильцов."
                                )
                                if yes
                                else "Выбранное возвращено на доработку. Причина и срок сохранены в напоминаниях."
                            )
                            st.session_state.decision_next = {
                                "page": "График бригад"
                                if yes and d["kind"] in {"ticket", "schedule"}
                                else "Планы"
                                if yes
                                else "Обзор",
                                "work_id": result.get("work_id"),
                            }
                            st.rerun()
            elif d["status"] == "rejected" and st.button("Вернуть на согласование", key="reopen-" + d["id"]):
                if api("POST", f"/drafts/{d['id']}/reopen"):
                    st.rerun()

elif page == "Планы":
    st.title("Планы и исполнение")
    pending = [
        d
        for d in api("GET", "/drafts") or []
        if d["kind"] == "schedule" and d["status"] in {"pending", "partial", "rejected"}
    ]
    with st.expander("Черновики и планы на доработке", expanded=bool(pending)):
        if not pending:
            st.caption("Нет планов на согласовании или доработке.")
        for d in pending:
            st.write(readable(d["payload"]["title"], NAMES) + " · " + STATUS.get(d["status"], d["status"]))
            if st.button("Открыть этот план", key="open-plan-" + d["id"]):
                go("Согласование", focus_draft=d["id"])
    st.subheader("Работы и следующий этап")
    works = api("GET", "/work-orders") or []
    table(works, ["title", "status", "crew", "starts_at", "ends_at", "completion_note"])
    if st.button("Перейти к планированию и исполнению работ"):
        go("График бригад")
    st.subheader("Утверждённые планы и уведомления")
    publications = api("GET", "/publications") or []
    if not publications:
        st.info("Утверждённые графики и уведомления появятся здесь после согласования.")
    for pub in publications:
        p = pub["payload"]
        with st.container(border=True):
            st.subheader(readable(p["title"], NAMES))
            if p.get("validated_plan"):
                if p.get("partial_approval"):
                    st.warning(
                        "Согласована только часть пунктов. Полный план ещё требует решения; обязательные статьи бюджета могут оставаться на согласовании."
                    )
                plan_view(p["validated_plan"])
            else:
                st.write(readable(p["body"], NAMES))
            sources(p.get("sources", []))

elif page == "Уведомления":
    st.title("Уведомления дома")
    items = api("GET", "/notifications") or []
    if not items:
        st.info("Новых уведомлений нет.")
    for item in items:
        with st.container(border=True):
            st.subheader(item["title"])
            if item.get("zone_id"):
                st.caption(NAMES.get(item["zone_id"], "Весь дом"))
            st.write(readable(item["body"], NAMES))
    if st.button("Перейти к моим обращениям"):
        go("Мои обращения")
