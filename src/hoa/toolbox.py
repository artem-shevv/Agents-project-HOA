"""Inspectable function tools: short purpose, actual source and source links."""

import ast
from functools import lru_cache
from pathlib import Path

REPOSITORY = "https://github.com/artem-shevv/Agents-project-HOA/blob/main/"
TOOL_INFO = {
    "get_house_context": (
        "Данные дома",
        "Дом, дата расчёта и доступные подъезды.",
        "Неизвестны дом или дата?",
        "overview",
    ),
    "search_documents": (
        "Поиск по смыслу",
        "Ищет по смыслу заголовки и фрагменты в Qdrant с фильтром дома и темы.",
        "Нужно найти источник?",
        None,
    ),
    "read_document": (
        "Чтение документа",
        "Читает полный документ из SQLite с проверкой доступа.",
        "Нужен первоисточник?",
        None,
    ),
    "analyze_consumption": (
        "Анализ потребления",
        "Сравнивает показания, отмечает рост и неполные данные.",
        "Нужна проверка динамики?",
        "consumption",
    ),
    "find_incidents": (
        "Осмотры и отключения",
        "Возвращает известные события нужного подъезда.",
        "Нужно проверить сообщение или гипотезу?",
        "incidents",
    ),
    "check_tariffs": (
        "Проверка тарифов",
        "Проверяет реестр, статус, дату и область действия акта.",
        "Нужно проверить применимость тарифа?",
        "tariffs",
    ),
    "compare_contractor_quotes": (
        "Сравнение смет",
        "Сверяет полную цену, исключения и гарантию с ТЗ.",
        "Нужен выбор подрядчика?",
        "compare_quotes",
    ),
    "plan_maintenance": (
        "Подбор графика",
        "CP-SAT планирует все готовые или указанные работы; учитывает смены, занятость, поставки и зависимости.",
        "Нужно проверить выполнимость графика?",
        "schedule",
    ),
    "calculate_budget": (
        "Расчёт бюджета",
        "CP-SAT сохраняет обязательные статьи и резерв в пределах лимита.",
        "Нужен расчёт при заданном лимите?",
        "budget",
    ),
    "check_meeting_decisions": (
        "Проверка решений",
        "Сверяет статус задачи с актом и сроком исполнения.",
        "Нужна проверка доказательств исполнения?",
        "decisions",
    ),
    "prepare_action": (
        "Сохранение черновика",
        "Сохраняет черновик с документами либо по неподтверждённому сообщению; не утверждает.",
        "Запрошено действие и есть основания?",
        None,
    ),
}


@lru_cache
def source_info(name):
    path = Path(__file__).with_name("agent.py")
    source = path.read_text(encoding="utf-8")
    cls = next(n for n in ast.parse(source).body if isinstance(n, ast.ClassDef) and n.name == "Tools")
    function = next(n for n in cls.body if isinstance(n, ast.AsyncFunctionDef) and n.name == name)
    registration = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "exposed")
    result = {
        "signature": "async def " + name + "(" + ast.unparse(function.args) + ")",
        "code": "\n".join(source.splitlines()[function.lineno - 1 : function.end_lineno]),
        "link": REPOSITORY + f"src/hoa/agent.py#L{function.lineno}",
        "registration_link": REPOSITORY + f"src/hoa/agent.py#L{registration.lineno}",
    }
    method = TOOL_INFO[name][3]
    if method:
        domain = Path(__file__).with_name("domain.py").read_text(encoding="utf-8")
        node = next(
            n for n in ast.walk(ast.parse(domain)) if isinstance(n, ast.FunctionDef) and n.name == method
        )
        result["calculation_link"] = REPOSITORY + f"src/hoa/domain.py#L{node.lineno}"
    return result


def render_tools(names=None):
    import streamlit as st

    selected = list(names or TOOL_INFO)
    st.caption(
        "Агент выбирает функции и их порядок по вопросу и полученным данным. Сами функции читают источники и выполняют проверяемые расчёты."
    )
    for name in selected:
        info = TOOL_INFO[name]
        source = source_info(name)
        st.markdown(f"**`{name}`** — {info[1]} [Код функции]({source['link']})")
    choice = st.selectbox(
        "Показать исходный код function tool",
        selected,
        format_func=lambda x: TOOL_INFO[x][0],
        key="inspect-tool-" + "-".join(selected),
    )
    source = source_info(choice)
    st.code(source["code"], language="python")
    if source.get("calculation_link"):
        st.markdown("[Реализация расчёта в domain.py](" + source["calculation_link"] + ")")
    st.markdown("[Где ADK получает функции: Tools.exposed()](" + source["registration_link"] + ")")
