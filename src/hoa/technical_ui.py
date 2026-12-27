"""Reproduce the algorithms and the tool boundary without calls to the model."""

import asyncio
import inspect
from textwrap import dedent

import altair as alt
import pandas as pd
import streamlit as st

from hoa.scheduling import solve_schedule
from hoa.search import Search, chunks, document_payload, embedding_text, qdrant_filter, query_variants
from hoa.toolbox import source_info


def search_code():
    st.subheader("Как работает поиск в Qdrant")
    st.write(
        "FastEmbed превращает заголовок и фрагмент текста в вектор. Qdrant ищет близкие векторы "
        "с учётом дома, доступных документов, выбранной работы и дат. Для «свет» проверяется и вариант "
        "с термином «освещение». Без фразы поиск идёт только по фильтрам."
    )
    snippets = [
        ("Текст, который преобразуем в вектор", (chunks, embedding_text)),
        ("Поля точки и запись в Qdrant", (document_payload, Search._upsert)),
        ("Точные фильтры", (qdrant_filter,)),
        ("Варианты фразы и поиск через клиент Qdrant", (query_variants, Search.retrieve)),
    ]
    code = "\n\n".join(
        f"# {label}\n" + "\n\n".join(dedent(inspect.getsource(fn)).rstrip() for fn in functions)
        for label, functions in snippets
    )
    st.code(code, language="python", height=460)


def planning_demo(api, names, tool_result):
    st.subheader("Как CP-SAT строит график")
    st.write(
        "Код проекта задаёт длительность, смены, занятость, квалификацию, порядок работ и сроки. "
        "OR-Tools ищет график с самым ранним окончанием последней работы."
    )
    st.caption(
        "Чтобы сравнить допустимый и невыполнимый графики, попробуйте сроки 0 и 1 час на исходных данных."
    )
    with st.form("cp-sat-preview"):
        use_example = st.checkbox("Исходные работы и смены из набора данных", value=True)
        deadline = st.number_input("Срок в часах от начала планирования (0 — исходные сроки)", 0, 168, 0)
        submitted = st.form_submit_button("Рассчитать без сохранения")
    if submitted:
        st.session_state["solver-preview"] = api(
            "POST", "/planning/preview", {"deadline_slot": deadline, "example": use_example}
        )
    if result := st.session_state.get("solver-preview"):
        tool_result({"tool": "plan_maintenance", "result": result})
        if result["schedule"]:
            rows = [
                {
                    "Работа": row["title"],
                    "Бригада": names.get(row["crew"], row["crew"]),
                    "Начало": row["start"],
                    "Окончание": row["end"],
                }
                for row in result["schedule"]
            ]
            st.altair_chart(
                alt.Chart(pd.DataFrame(rows))
                .mark_bar()
                .encode(
                    x=alt.X("Начало:Q", title="Часы от начала планирования"),
                    x2="Окончание:Q",
                    y=alt.Y("Работа:N", sort=None),
                    color="Бригада:N",
                    tooltip=["Работа", "Бригада", "Начало", "Окончание"],
                ),
                width="stretch",
            )
    st.write("Код решателя")
    st.code(inspect.getsource(solve_schedule), language="python", height=460)


async def preview_through_adk(api, deadline_slot):
    """Invoke an ADK tool with supplied arguments instead of asking the LLM to choose them."""
    from google.adk.agents import BaseAgent
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.sessions import InMemorySessionService
    from google.adk.tools import FunctionTool, ToolContext

    async def preview_schedule(deadline_slot: int) -> dict | None:
        """Calculate a sample crew schedule without writing an assignment."""
        return api("POST", "/planning/preview", {"deadline_slot": deadline_slot, "example": True})

    sessions = InMemorySessionService()
    session = await sessions.create_session(app_name="demo", user_id="demo")
    context = InvocationContext(
        session_service=sessions,
        session=session,
        agent=BaseAgent(name="demo"),
        invocation_id="plan-preview",
    )
    tool = FunctionTool(func=preview_schedule)
    return await tool.run_async(args={"deadline_slot": deadline_slot}, tool_context=ToolContext(context))


def framework_demo(api, tool_result):
    st.subheader("Граница между фреймворком и кодом проекта")
    st.markdown(
        "**Google ADK** управляет циклом агента: Runner передаёт вопрос модели, FunctionTool "
        "описывает Python-функцию и вызывает её, а callbacks передают события интерфейсу.\n\n"
        "**OpenAI Python SDK** здесь только HTTP-клиент. Наш адаптер `PolzaLlm` переводит запросы "
        "ADK в Chat Completions для Polza и переводит ответ обратно. OpenAI Agents SDK не используется.\n\n"
        "**Код проекта** решает, какие инструменты дать агенту, какие данные доступны роли "
        "и что можно согласовать. Поиск выполняет Qdrant, график рассчитывает OR-Tools."
    )
    st.mermaid_chart(
        """flowchart LR
        M["Модель через Polza: имя инструмента и аргументы"]
        A["ADK: вызывает FunctionTool"]
        P["Код проекта: данные, права и ограничения"]
        S["Qdrant или OR-Tools: выполняет операцию"]
        M --> A --> P --> S
        """,
        alt="Граница между моделью, ADK, кодом проекта и библиотеками",
    )
    st.write("Мини-демонстрация: ADK вызывает расчёт графика")
    st.caption(
        "Вы задаёте срок вместо модели. ADK вызывает инструмент, а наш API передаёт задачу тому же CP-SAT. "
        "Модель не вызывается, назначения не записываются."
    )
    with st.form("adk-boundary-preview"):
        deadline = st.number_input("Срок в часах (0 — исходные сроки)", 0, 168, 0, key="adk-deadline")
        submitted = st.form_submit_button("Вызвать инструмент через ADK")
    if submitted:
        result = asyncio.run(preview_through_adk(api, deadline))
        st.session_state["adk-boundary-preview-result"] = {"deadline": deadline, "result": result}
    if demo := st.session_state.get("adk-boundary-preview-result"):
        if demo["result"]:
            st.code(f'preview_schedule({{"deadline_slot": {demo["deadline"]}}})', language="text")
            tool_result({"tool": "plan_maintenance", "result": demo["result"]})
    st.write("Как выглядит рабочий инструмент агента")
    st.code(source_info("plan_maintenance")["code"], language="python")
