"""Optional guidance for residents, managers and project reviewers."""

import streamlit as st

from hoa.lifecycle import PATHS
from hoa.scenario_graphs import GRAPHS
from hoa.scenarios import SCENARIOS
from hoa.technical_ui import framework_demo, planning_demo, search_code
from hoa.toolbox import render_tools


def render(api, names, tool_result, manager):
    st.title("Справка")
    if not manager:
        st.write(
            "В «Моих обращениях» опишите проблему и следите за ответом. "
            "Сообщения о работах и отключениях приходят в «Уведомления»."
        )
        st.mermaid_chart(GRAPHS["incidents"], alt="Схема обработки обращения")
        return

    section = st.radio(
        "Раздел справки",
        ["Как начать", "Схемы задач", "Демонстрация", "Стек разработки"],
        horizontal=True,
        label_visibility="collapsed",
        key="help-section",
    )
    if section == "Как начать":
        st.markdown(
            "**Помощник** — задайте вопрос или выберите готовый пример.\n\n"
            "**Работы** — проверьте обращения жильцов и график бригад.\n\n"
            "**Согласование** — утвердите нужные пункты черновика или верните их на доработку.\n\n"
            "**Документы** — найдите или добавьте источник."
        )
    elif section == "Схемы задач":
        scenario = st.selectbox("Задача", list(SCENARIOS), format_func=lambda key: SCENARIOS[key]["title"])
        st.write(PATHS[scenario][0])
        st.caption(PATHS[scenario][1])
        st.mermaid_chart(GRAPHS[scenario], alt="Схема задачи: " + SCENARIOS[scenario]["title"])
    elif section == "Демонстрация":
        topic = st.selectbox(
            "Что посмотреть", ["Поиск в Qdrant", "Планирование CP-SAT", "Инструменты агента"]
        )
        if topic == "Поиск в Qdrant":
            search_code()
        elif topic == "Планирование CP-SAT":
            planning_demo(api, names, tool_result)
        else:
            framework_demo(api, tool_result)
            render_tools()
    else:
        development_stack()


def development_stack():
    st.subheader("Стек разработки")
    st.markdown(
        """| Где | Что используем | За что отвечает |
|---|---|---|
| Приложение | Python 3.12 | Общий язык интерфейса, API, инструментов и тестов. |
| Интерфейс | Streamlit, Altair, Mermaid | Формы и разделы кабинетов, диаграммы работ и схемы вызовов. |
| Сервер | FastAPI, Uvicorn, SSE | Запускает API, проверяет роли, передаёт браузеру события проверки. |
| Агент | Google ADK | Ведёт сессию и цикл вызовов через Runner, запускает FunctionTool и callbacks. |
| Связь с моделью | OpenAI Python SDK (`AsyncOpenAI`), API Polza | Отправляет Chat Completions через написанный в проекте адаптер `PolzaLlm`. |
| Данные | SQLite, aiosqlite | Хранит заявки, планы, документы, историю и события. aiosqlite обслуживает асинхронный путь агента. |
| Поиск | FastEmbed, Qdrant | FastEmbed строит векторы локально, Qdrant ищет по сходству и метаданным. |
| Расписание | Google OR-Tools CP-SAT | Решает задачу графика по ограничениям, заданным в нашем коде. |
| Запуск и проверка | Docker Compose, pytest | Запускает интерфейс, API и Qdrant; pytest проверяет механику решений и интерфейс. |
"""
    )
