"""Reproduce the two algorithms from the manager interface without model calls."""

import inspect

import altair as alt
import pandas as pd
import streamlit as st

from hoa.scheduling import solve_schedule
from hoa.search import Search, document_payload, embedding_text, qdrant_filter


def search_code():
    with st.expander("Как работает поиск в Qdrant · исходный код"):
        st.caption(
            "Вектор: заголовок + фрагмент извлечённого текста. Qdrant ранжирует по косинусному сходству. "
            "Дом, доступный источник, работа и дата — точные фильтры. Без фразы выполняется выборка по фильтрам."
        )
        for label, fn in [
            ("Что попадает в вектор", embedding_text),
            ("Метаданные точки", document_payload),
            ("Условия отбора", qdrant_filter),
            ("Запрос к Qdrant", Search.retrieve),
        ]:
            st.write(label)
            st.code(inspect.getsource(fn), language="python")


def planning_demo(api, names, tool_result):
    with st.expander("Как CP-SAT строит график · интерактивный пример"):
        st.caption(
            "Для каждой работы решатель выбирает одну подходящую бригаду и время начала. "
            "Окончание = начало + длительность. Работа должна целиком поместиться в смену, "
            "не пересечься с перерывом или другой работой и начаться после предшественника. "
            "Цель — как можно раньше закончить последнюю работу."
        )
        st.caption(
            "Исходный пример доступен и после выполнения всех работ. Попробуйте крайний слот 0 "
            "(исходные сроки), затем 1. В этом примере работы не успеют закончиться за час."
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
                st.metric("Часовой слот окончания последней работы", result["makespan_hours"])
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
        st.code(inspect.getsource(solve_schedule), language="python")
