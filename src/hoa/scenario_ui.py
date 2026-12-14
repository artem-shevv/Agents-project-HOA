"""Guided assistant: a question first, supporting data and trace on request."""

import uuid

import pandas as pd
import streamlit as st

from hoa.presentation import readable
from hoa.scenario_graphs import execution_graph
from hoa.scenarios import QUICK_QUESTIONS, SCENARIOS


def task_data(api, scenario, names, table):
    if scenario == "consumption":
        ledger = api("GET", "/ledger") or []
        if ledger:
            frame = pd.DataFrame(ledger)
            frame["Подъезд"] = frame["zone_id"].map(lambda x: names.get(x, x))
            frame.loc[frame["status"] != "verified", "quantity"] = None
            chart = st.radio("График", ["Потребление", "Расходы"], horizontal=True)
            column, unit = ("quantity", "кВт·ч") if chart == "Потребление" else ("cost_rub", "₽")
            st.line_chart(
                frame.pivot(index="period", columns="Подъезд", values=column),
                x_label="Месяц",
                y_label=unit,
            )
        table(ledger, ["period", "zone_id", "quantity", "status", "rate_rub", "cost_rub"])
    elif scenario == "incidents":
        table(api("GET", "/records/incident") or [], ["title", "zone_id", "date", "status", "evidence"])
    elif scenario == "quotes":
        st.write("Техническое задание")
        table(api("GET", "/records/scope") or [], ["title", "required", "min_warranty_months"])
        table(
            api("GET", "/records/quote") or [],
            ["contractor", "labor_rub", "materials_rub", "exclusions", "warranty_months", "days"],
        )
    elif scenario == "schedule":
        calendar = api("GET", "/calendar") or {}
        st.write("Ожидают назначения")
        table(calendar.get("jobs", []), ["title", "skill", "duration", "depends_on"])
        st.write("Уже назначены")
        table(calendar.get("assignments", []), ["title", "crew", "starts_at", "ends_at"])
    else:
        table(api("GET", "/documents") or [], ["title", "status"])


def trace_view(events, scenario, tool_result, tool_names, key):
    if not events:
        st.caption("Пока нет записанных шагов.")
        return
    st.mermaid_chart(execution_graph(events, scenario), alt="Граф выполненных шагов")
    st.caption("На схеме выделены выполненные шаги. Номера соответствуют порядку вызовов.")
    results = [event["data"] for event in events if event["type"] == "tool_result"]
    if results:
        step = st.selectbox(
            "Результат шага",
            list(range(len(results))),
            format_func=lambda i: f"{i + 1}. " + tool_names.get(results[i]["tool"], results[i]["tool"]),
            key="trace-step-" + key,
        )
        tool_result(results[step])


def render(api, names, table, tool_result, watch, tool_names, ready, navigate):
    st.title("Помощник")
    if pending := st.session_state.pop("pending_scenario", None):
        st.session_state.evaluation_scenario = pending["scenario"]
        st.session_state["task-" + pending["scenario"]] = pending["text"]
    scenario = st.selectbox(
        "Тема вопроса",
        list(SCENARIOS),
        format_func=lambda key: SCENARIOS[key]["title"],
        key="evaluation_scenario",
    )
    spec = SCENARIOS[scenario]
    st.caption(spec["goal"])
    title = "Проверка · " + spec["title"]
    active = st.session_state.setdefault("review_sessions", {})
    session = active.get(scenario)
    prompt_key = "task-" + scenario
    example_key = "example-" + scenario
    examples = dict(QUICK_QUESTIONS[scenario])

    def use_example():
        label = st.session_state[example_key]
        if label:
            st.session_state[prompt_key] = examples[label]

    st.selectbox(
        "Готовый вопрос (необязательно)",
        [None, *examples],
        format_func=lambda label: label or "Выбрать пример",
        key=example_key,
        on_change=use_example,
    )
    with st.form("scenario-task-" + scenario):
        prompt = st.text_area("Ваш вопрос", key=prompt_key, height=125, max_chars=4000)
        submitted = st.form_submit_button("Отправить агенту", type="primary", disabled=not ready)
    if submitted:
        if len(prompt.strip()) < 3:
            st.warning("Введите вопрос или выберите готовый пример.")
        else:
            if not session:
                created = api("POST", "/sessions", {"title": title})
                session = created["id"] if created else None
                if session:
                    active[scenario] = session
            if session:
                created = api(
                    "POST",
                    "/runs",
                    {"session_id": session, "text": prompt, "nonce": uuid.uuid4().hex, "scenario": scenario},
                )
                if created:
                    st.session_state["run-picker-" + scenario] = created["id"]
                    st.session_state["follow-run-" + scenario] = created["id"]
                    st.rerun()

    history = api("GET", f"/sessions/{session}/runs") if session else []
    chosen = None
    if history:
        ids = [row["id"] for row in reversed(history)]
        by_id = {row["id"]: row for row in history}
        chosen = st.session_state.get("run-picker-" + scenario) or ids[0]
        run = by_id.get(chosen, by_id[ids[0]])
        chosen = run["id"]
        st.subheader("Ответ")
        if run["status"] in {"queued", "running"}:
            follow_key = "follow-run-" + scenario
            if st.session_state.get(follow_key) == chosen or st.button(
                "Показать ход выполнения", key="follow-" + chosen
            ):
                st.session_state.pop(follow_key, None)
                if watch(chosen, show_details=False):
                    st.rerun()
            else:
                st.caption("Запрос ещё выполняется.")
        elif run.get("error"):
            st.error(run["error"])
        elif run.get("answer"):
            st.markdown(readable(run["answer"], names))
        outcome = api("GET", f"/runs/{chosen}/outcome") or {}
        if outcome.get("page"):
            st.caption(outcome["label"] + " · " + outcome["message"])
            if st.button("Продолжить: " + outcome["page"], key="continue-" + chosen):
                navigate(
                    outcome["page"], focus_draft=outcome.get("draft_id"), focus_work=outcome.get("work_id")
                )
        if run["status"] not in {"queued", "running"}:
            with st.expander("Ход проверки и источники"):
                events = api("GET", f"/runs/{chosen}/trace") or []
                trace_view(events, scenario, tool_result, tool_names, chosen)

    with st.expander("Данные по теме"):
        task_data(api, scenario, names, table)
    with st.expander("История запросов"):
        if session and st.button("Начать новый диалог", key="fresh-" + scenario):
            active.pop(scenario, None)
            st.session_state.pop("run-picker-" + scenario, None)
            st.session_state.pop("follow-run-" + scenario, None)
            st.rerun()
        if history and len(history) > 1:
            st.selectbox(
                "Запрос в текущем диалоге",
                ids,
                format_func=lambda id: readable(by_id[id]["prompt"][:100], names),
                key="run-picker-" + scenario,
            )
        previous = [
            row for row in api("GET", "/sessions") or [] if row["title"] == title and row["id"] != session
        ]
        if previous:
            labels = {row["id"]: f"Диалог {len(previous) - i}" for i, row in enumerate(previous)}
            past = st.selectbox(
                "Сохранённый диалог",
                [None, *labels],
                format_func=lambda id: labels.get(id, "Выбрать диалог"),
                key="past-" + scenario,
            )
            if past and st.button("Открыть диалог", key="open-past-" + scenario):
                active[scenario] = past
                st.session_state.pop("run-picker-" + scenario, None)
                st.rerun()
        elif not history:
            st.caption("Сохранённых запросов пока нет.")
