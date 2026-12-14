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


def render_tools():
    import streamlit as st

    st.subheader("Инструменты в проекте")
    rows = ["| Инструмент | Что делает |", "|---|---|"]
    for name, (_, description, _, _) in TOOL_INFO.items():
        source = source_info(name)
        rows.append(f"| [`{name}`]({source['link']}) | {description} |")
    st.markdown("\n".join(rows))
