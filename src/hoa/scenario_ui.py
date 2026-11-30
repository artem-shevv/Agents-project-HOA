"""Data → editable agent task → observed tools → grounded answer, in one workspace."""

from __future__ import annotations

import uuid

import altair as alt
import pandas as pd
import streamlit as st

from hoa.lifecycle import PATHS
from hoa.presentation import STATUS, readable
from hoa.scenario_graphs import GRAPHS, execution_graph
from hoa.scenarios import COMMON, QUICK_QUESTIONS, SCENARIOS, SHORT_ROUTES, assessment
from hoa.toolbox import render_tools


def choose_question(scenario, text):
    st.session_state["task-" + scenario] = text


def render(api, names, table, tool_result, watch, tool_names, ready, navigate):
    st.title("Проверка агентских сценариев")
    st.caption(
        "Выберите задачу, изучите исходные данные и задайте свой вопрос. Агент сам выбирает инструменты внутри рабочей области."
    )
    if pending := st.session_state.pop("pending_scenario", None):
        st.session_state.evaluation_scenario = pending["scenario"]
        st.session_state["task-" + pending["scenario"]] = pending["text"]
    scenario = st.radio(
        "Сценарий",
        list(SCENARIOS),
        horizontal=True,
        format_func=lambda x: SCENARIOS[x]["title"],
        key="evaluation_scenario",
    )
    spec = SCENARIOS[scenario]
    st.subheader(spec["goal"])
    st.caption(SHORT_ROUTES[scenario])
    with st.expander("Путь до завершения сценария"):
        st.write(PATHS[scenario][0])
        st.caption(PATHS[scenario][1])
    with st.expander("Схема сценария: где агент выбирает следующий шаг"):
        st.mermaid_chart(GRAPHS[scenario], alt="Возможные ветки сценария «" + spec["title"] + "»")
        st.caption("Это возможные ветки. Выполненный путь появится отдельно после вашего запроса.")
    with st.expander("Function tools: описание и исходный код"):
        render_tools(sorted(COMMON | set(spec["tools"])))

    data = {kind: api("GET", "/records/" + kind) or [] for kind in spec["data"]}
    st.subheader("1. Исходные данные")
    if scenario == "consumption":
        ledger = api("GET", "/ledger") or []
        if ledger:
            frame = pd.DataFrame(ledger)
            frame["Подъезд"] = frame["zone_id"].map(lambda x: names.get(x, x))
            a, b = st.tabs(["Расходы, ₽", "Потребление, кВт·ч"])
            with a:
                st.line_chart(
                    frame.pivot(index="period", columns="Подъезд", values="cost_rub"),
                    x_label="Месяц",
                    y_label="Расходы, ₽",
                )
            with b:
                # Unverified measurements stay in the ledger, but not as trusted chart points.
                frame.loc[frame["status"] != "verified", "quantity"] = None
                st.line_chart(
                    frame.pivot(index="period", columns="Подъезд", values="quantity"),
                    x_label="Месяц",
                    y_label="кВт·ч",
                )
            st.caption(
                "Расходы — проверенный объём × тариф на конец месяца. Пропуски и неполная замена счётчика не считаются нулём."
            )
            table(
                ledger, ["period", "zone_id", "quantity", "status", "rate_rub", "cost_rub", "tariff_source"]
            )
        with st.expander("Осмотры и события"):
            table(data["incident"], ["title", "zone_id", "date", "status", "evidence"])
    elif scenario == "tariffs":
        table(
            data["regulation"],
            [
                "title",
                "status",
                "scope",
                "source_registry",
                "effective_from",
                "effective_to",
                "kopecks_per_unit",
            ],
        )
        st.caption(
            "Это входные записи. Их применимость и достоверность агент проверит инструментом, а не по одному заголовку."
        )
    elif scenario == "incidents":
        table(data["incident"], ["title", "zone_id", "date", "status", "evidence"])
        st.caption(
            "Здесь можно проверить анализ сообщения и черновик заявки. Отправка обращения жильцом и дальнейшие статусы — в разделе «Обращения и работы»."
        )
    elif scenario == "quotes":
        st.write("Техническое задание")
        table(data["scope"], ["title", "required", "min_warranty_months"])
        table(
            data["quote"],
            ["contractor", "labor_rub", "materials_rub", "exclusions", "warranty_months", "days"],
        )
        rows = [
            {"Подрядчик": r["contractor"], "Работы, ₽": r["labor_rub"], "Материалы, ₽": r["materials_rub"]}
            for r in data["quote"]
        ]
        if rows:
            st.bar_chart(pd.DataFrame(rows).set_index("Подрядчик"), stack=True)
        st.caption(
            "Отсутствующая цена материалов не делает предложение дешёвым; агент должен проверить полноту цены и условия ТЗ."
        )
    elif scenario == "schedule":
        calendar = api("GET", "/calendar") or {}
        crews = {r["id"]: r["name"] for r in calendar.get("crews", [])}
        bars = []
        for key, kind in [
            ("shifts", "Смена"),
            ("unavailable", "Занятость"),
            ("assignments", "Назначенная работа"),
        ]:
            for row in calendar.get(key, []):
                bars.append(
                    {
                        "Бригада": crews.get(row["crew"], row.get("name", "Бригада")),
                        "Начало": row["starts_at"][:16],
                        "Окончание": row["ends_at"][:16],
                        "Тип": kind,
                        "Работа": readable(row.get("title", kind), names),
                    }
                )
        if bars:
            st.altair_chart(
                alt.Chart(pd.DataFrame(bars))
                .mark_bar()
                .encode(
                    x=alt.X("Начало:T", axis=alt.Axis(format="%d.%m %H:%M")),
                    x2="Окончание:T",
                    y="Бригада:N",
                    color=alt.Color(
                        "Тип:N",
                        scale=alt.Scale(
                            domain=["Смена", "Занятость", "Назначенная работа"],
                            range=["#dfe9ee", "#8996a0", "#16766d"],
                        ),
                    ),
                    tooltip=["Бригада", "Работа", "Начало", "Окончание"],
                )
                .properties(height=240),
                width="stretch",
            )
        st.write("Ожидают назначения")
        table(calendar.get("jobs", []), ["title", "skill", "duration", "depends_on"])
        st.caption(
            "Нулевой крайний слот в запросе означает исходные сроки. Слот 1 — проверка невозможного графика. Уже назначенные работы исключаются из нового расчёта."
        )
        if not calendar.get("jobs"):
            st.info(
                "Все готовые работы назначены. Для нового графика одобрите заявку и укажите специальность и длительность; пустой график — корректный результат проверки."
            )
    elif scenario == "budget":
        rows = data["budget"]
        table(rows, ["title", "cost_rub", "mandatory", "priority"])
        if rows:
            st.bar_chart(
                pd.DataFrame([{"Статья": r["title"], "Сумма, ₽": r["cost_rub"]} for r in rows]).set_index(
                    "Статья"
                ),
                horizontal=True,
            )
        st.caption(
            "Измените лимит в запросе: 155000 ₽ — обычный расчёт, 10000 ₽ — проверка дефицита обязательных расходов."
        )
    elif scenario == "decisions":
        st.caption(
            "Это статусы из исходного протокола, а не результат агента. Их ещё нужно сверить с актами."
        )
        table(data["decision"], ["title", "due", "task_status", "completion_doc"])
        st.caption(
            "В таблице заявленный статус. Агент должен отдельно проверить наличие и статус подтверждающего акта."
        )
    else:
        documents = api("GET", "/documents") or []
        table(documents, ["title", "status"])
        st.caption(
            "Попробуйте другую формулировку: «свет не гаснет в техническом помещении». Агент должен найти и прочитать документ без знания его имени."
        )

    st.subheader("2. Задача агенту")
    title = "Проверка · " + spec["title"]
    active = st.session_state.setdefault("review_sessions", {})
    session = active.get(scenario)
    prompt_key = "task-" + scenario
    st.caption("Быстрый вопрос только заполнит форму. Затем нажмите «Отправить агенту».")
    for index, ((label, text), column) in enumerate(zip(QUICK_QUESTIONS[scenario], st.columns(3))):
        column.button(
            label,
            key=f"quick-{scenario}-{index}",
            width="stretch",
            on_click=choose_question,
            args=(scenario, text),
        )
    with st.form("scenario-task-" + scenario):
        prompt = st.text_area(
            "Запрос — можно изменить или задать уточнение",
            spec["prompt"],
            height=145,
            key=prompt_key,
            max_chars=4000,
        )
        submitted = st.form_submit_button("Отправить агенту", type="primary", disabled=not ready)
    if st.button("Начать проверку без прежнего контекста", key="fresh-" + scenario):
        active.pop(scenario, None)
        st.session_state.pop("run-picker-" + scenario, None)
        st.session_state.pop("follow-run-" + scenario, None)
        st.rerun()
    if st.toggle("Открыть предыдущие проверки", key="history-" + scenario):
        previous = [s for s in api("GET", "/sessions") or [] if s["title"] == title]
        if previous:
            past = st.selectbox(
                "Сохранённый диалог",
                [s["id"] for s in previous],
                format_func=lambda x: (
                    "Диалог " + str(next(i + 1 for i, s in enumerate(previous) if s["id"] == x))
                ),
                key="past-" + scenario,
            )
            if st.button("Открыть выбранную проверку", key="open-past-" + scenario):
                active[scenario] = past
                st.session_state.pop("run-picker-" + scenario, None)
                st.rerun()
        else:
            st.info("Предыдущих проверок пока нет.")
    if submitted:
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

    st.subheader("3. Результат и проверяемые действия")
    history = api("GET", f"/sessions/{session}/runs") if session else []
    if not history:
        st.info("Ещё не запущено. Ответ, фактический граф вызовов и черновики появятся после вашего запроса.")
        return
    ids = [r["id"] for r in reversed(history)]
    by_id = {r["id"]: r for r in history}
    chosen = st.selectbox(
        "Запуск в этом сценарии",
        ids,
        format_func=lambda x: readable(by_id[x]["prompt"][:100], names),
        key="run-picker-" + scenario,
    )
    run = by_id[chosen]
    if run["status"] in {"queued", "running"}:
        follow_key = "follow-run-" + scenario
        if st.session_state.get(follow_key) == chosen or st.button(
            "Показать ход выполнения", key="follow-" + chosen
        ):
            watch(chosen)
            st.session_state.pop(follow_key, None)
        else:
            st.info(
                "Проверка выполняется. Можно посмотреть её ход, обновить результат или перейти к другой задаче."
            )
            if st.button("Обновить результат", key="refresh-" + chosen):
                st.rerun()
    else:
        st.caption(STATUS.get(run["status"], run["status"]))
        if run.get("error"):
            st.error(run["error"])
        if run.get("answer"):
            st.markdown(readable(run["answer"], names))
    events = api("GET", f"/runs/{chosen}/trace") or []
    with st.expander("Фактический граф работы по этому запросу"):
        st.mermaid_chart(execution_graph(events, scenario), alt="Наблюдаемый путь запроса на исходной схеме")
        st.caption(
            "Исходная схема сохранена. Зелёные ветки использованы; номера совпадают с шагами таблицы ниже. Несколько номеров у поиска или чтения показывают повторные вызовы. Серые ветки остались возможными. Это журнал наблюдений, а не скрытые рассуждения."
        )
    observed = assessment(scenario, events)
    for row in observed:
        st.write(("✓ " if row["observed"] else "○ Не вызван: ") + tool_names.get(row["tool"], row["tool"]))
    st.caption(
        "Это проверка факта вызова. Содержание вывода, ограничения и источники оцените по результатам ниже; другой вопрос может требовать другого набора инструментов."
    )
    steps = [
        {
            "Шаг": i + 1,
            "Действие": tool_names.get(e["data"]["tool"], e["data"]["tool"]),
            "Результат": "Ошибка / уточнение" if e["data"]["result"].get("error") else "Получены данные",
        }
        for i, e in enumerate(e for e in events if e["type"] == "tool_result")
    ]
    if steps:
        st.dataframe(pd.DataFrame(steps), hide_index=True, width="stretch")
    for i, event in enumerate(e for e in events if e["type"] == "tool_result"):
        with st.expander(f"Шаг {i + 1}. " + tool_names.get(event["data"]["tool"], event["data"]["tool"])):
            tool_result(event["data"])
    outcome = api("GET", f"/runs/{chosen}/outcome") or {}
    if outcome:
        st.subheader("4. Текущий этап и следующий шаг")
        st.write(outcome["label"])
        st.info(outcome["message"])
        if outcome.get("page") and st.button("Продолжить: " + outcome["page"], key="continue-" + chosen):
            navigate(outcome["page"], focus_draft=outcome.get("draft_id"), focus_work=outcome.get("work_id"))
