"""One branching topology, with observed step numbers overlaid on its existing edges."""

import json

from hoa.scenarios import SCENARIOS
from hoa.toolbox import TOOL_INFO

DECISIONS = {
    "consumption": ("Рост, норма или пропуски?", "Нужны осмотры / источник", "Неполные показания"),
    "tariffs": (
        "Акт применим на нужную дату?",
        "Проверить другой акт / объём",
        "Нет подходящего акта / объёма",
    ),
    "incidents": (
        "Событие подтверждено документами?",
        "Поискать / прочитать ещё",
        "Нет документа: сообщение требует проверки",
    ),
    "quotes": ("Цена и условия полные?", "Прочитать ТЗ / смету", "Неизвестная цена / исключения"),
    "schedule": ("График выполним?", "Проверить условия", "Невыполнимо / уточнить срок"),
    "budget": ("Хватает на обязательные статьи?", "Сравнить разрешённый вариант", "Дефицит / уточнить лимит"),
    "decisions": ("Есть акт и какой срок?", "Проверить первоисточник", "Нет доказательства исполнения"),
    "documents": (
        "Источник подходит к вопросу?",
        "Изменить поиск / прочитать ещё",
        "Подтверждения не найдены",
    ),
}


def _label(text):
    return json.dumps(text, ensure_ascii=False)


def _diagram(scenario, events=None):
    spec = SCENARIOS.get(scenario, SCENARIOS["documents"])
    scenario = scenario if scenario in DECISIONS else "documents"
    names = list(
        dict.fromkeys(
            ["get_house_context", "search_documents", "read_document", *spec["tools"], "prepare_action"]
        )
    )
    steps = {}
    missing, erroneous, draft_steps = [], set(), []
    observed = [e["data"] for e in events or [] if e["type"] == "tool_result"]
    feedback_steps = []
    seen_result, after_feedback, step = False, False, 0
    for event in events or []:
        if event["type"] == "model":
            after_feedback = seen_result
        elif event["type"] == "tool_result":
            step += 1
            seen_result = True
            if after_feedback:
                feedback_steps.append(step)
    for index, data in enumerate(observed, 1):
        name, result = data["tool"], data["result"]
        steps.setdefault(name, []).append(index)
        if result.get("error"):
            erroneous.add(name)
        if (
            result.get("error")
            or result.get("status") in {"no_matches", "needs_evidence", "INFEASIBLE"}
            or result.get("evidence_status") == "unverified_report"
        ):
            missing.append(index)
        if name == "prepare_action" and result.get("status") == "pending":
            draft_steps.append(index)
    final = any(e["type"] == "final" for e in events or [])
    failed = any(e["type"] == "error" for e in events or [])
    lines = [
        "flowchart LR",
        'Q["Запрос пользователя"]',
        'AGENT{"Агент выбирает действие"}',
        "CHECK{" + _label(DECISIONS[scenario][0]) + "}",
        'LIMIT["Недостаточно данных / требуется проверка"]',
        'HUMAN["Черновик сохранён; ждёт человека"]',
        'ANSWER["Ответ / предварительное предложение"]',
        'FAIL["Техническая ошибка; журнал сохранён"]',
    ]
    edges, active_edges, active_nodes = [], [], set()

    def edge(start, end, label="", active=False):
        index = len(edges)
        edges.append(f"{start} -->" + (f"|{_label(label)}|" if label else "") + f" {end}")
        if active:
            active_edges.append(index)
            active_nodes.update([start, end])

    edge("Q", "AGENT", active=bool(events))
    for index, name in enumerate(names):
        node = "TOOL" + str(index)
        numbers = steps.get(name, [])
        title = TOOL_INFO[name][0] + (" · шаги " + ", ".join(map(str, numbers)) if numbers else "")
        lines.append(f"{node}[{_label(title)}]")
        edge(
            "AGENT",
            node,
            "Шаги " + ", ".join(map(str, numbers)) if numbers else "может выбрать",
            bool(numbers),
        )
        edge(node, "CHECK", "наблюдение", bool(numbers))
        if name in erroneous:
            lines.append(f"class {node} issue;")
    edge(
        "CHECK",
        "AGENT",
        DECISIONS[scenario][1]
        + (" · следующие шаги " + ", ".join(map(str, feedback_steps)) if feedback_steps else ""),
        bool(feedback_steps),
    )
    edge(
        "CHECK",
        "LIMIT",
        DECISIONS[scenario][2] + (" · шаги " + ", ".join(map(str, missing)) if missing else ""),
        bool(missing),
    )
    edge(
        "LIMIT",
        "AGENT",
        "дополнительная проверка",
        bool(missing and any(i > min(missing) for i in feedback_steps)),
    )
    edge("LIMIT", "ANSWER", "предварительный вывод", bool(missing and final and not draft_steps))
    edge(
        "CHECK",
        "HUMAN",
        "черновик · шаги " + ", ".join(map(str, draft_steps))
        if draft_steps
        else "нужен черновик и выполнены условия",
        bool(draft_steps),
    )
    edge("HUMAN", "ANSWER", "сообщить об ожидании решения", bool(draft_steps and final))
    edge("CHECK", "ANSWER", "завершить ответ", final and bool(observed) and not draft_steps and not missing)
    edge("AGENT", "ANSWER", "достаточно контекста / отказ по теме", final and not observed)
    edge("AGENT", "FAIL", "техническая ошибка", failed)
    lines.extend(edges)
    lines.extend(
        [
            "classDef active fill:mintcream,stroke:seagreen,stroke-width:2px,color:darkslategray;",
            "classDef issue fill:cornsilk,stroke:darkorange,stroke-width:2px,color:saddlebrown;",
        ]
    )
    if active_nodes:
        lines.append("class " + ",".join(sorted(active_nodes)) + " active;")
    if events is not None:
        lines.append("linkStyle default stroke:lightgray,color:slategray;")
        if active_edges:
            lines.append(
                "linkStyle "
                + ",".join(map(str, active_edges))
                + " stroke:seagreen,stroke-width:3px,color:darkgreen;"
            )
    return "\n".join(lines)


GRAPHS = {name: _diagram(name) for name in SCENARIOS}


def execution_graph(events, scenario="documents"):
    return _diagram(scenario, events)


def tool_graph(name):
    title, _, condition, _ = TOOL_INFO[name]
    return f'''flowchart LR
 Q[Вопрос] --> A{{"{condition}"}}
 A -->|Да| T["{name}"]
 T --> D["{title}: результат функции"]
 D --> C{{Достаточно данных?}}
 C -->|Да| R[Ответ / следующий шаг]
 C -->|Нет| N[Другой инструмент / уточнение]
 A -->|Нет| N'''
