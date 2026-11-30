"""Keep concise scenario instructions and diagrams in sync with the UI."""

from hoa.config import ROOT
from hoa.lifecycle import PATHS
from hoa.scenario_graphs import GRAPHS, tool_graph
from hoa.scenarios import QUICK_QUESTIONS, SCENARIOS, SHORT_ROUTES
from hoa.toolbox import TOOL_INFO, source_info

FILES = [
    "01-house-context.md",
    "02-semantic-search.md",
    "03-read-document.md",
    "04-consumption.md",
    "05-incidents.md",
    "06-tariffs.md",
    "07-quotes.md",
    "08-schedule.md",
    "09-budget.md",
    "10-decisions.md",
    "11-draft-approval.md",
]


def main():
    folder = ROOT / "scenarios"
    for name, filename in zip(TOOL_INFO, FILES):
        label, description, _, _ = TOOL_INFO[name]
        link = source_info(name)["link"]
        (folder / filename).write_text(
            f"# {label}: `{name}`\n\n{description} [Код функции]({link}).\n\nВопрос → агент выбирает функцию → результат → ответ либо следующий инструмент.\n\n```mermaid\n{tool_graph(name)}\n```\n",
            encoding="utf-8",
        )
    lines = [
        "# Проверка агента",
        "",
        "**Сайт → Менеджер → Проверка агента → сценарий → быстрый вопрос → Отправить агенту.**",
        "",
        "Вопросы только заполняют форму. До отправки нет ответа или черновика. Схема выбора раскрывается над данными, фактический граф вызовов — под результатом.",
        "",
        "| Сценарий | Краткий путь | Быстрые вопросы |",
        "|---|---|---|",
    ]
    for name, spec in SCENARIOS.items():
        lines.append(
            f"| [{spec['title']}](#{name}) | {SHORT_ROUTES[name]} | "
            + "; ".join(label for label, _ in QUICK_QUESTIONS[name])
            + " |"
        )
    lines.extend(
        [
            "",
            "## Пути до логического завершения",
            "",
            "| Сценарий | Путь | Критерий завершения |",
            "|---|---|---|",
        ]
    )
    for name, spec in SCENARIOS.items():
        route, terminal = PATHS[name]
        lines.append(f"| {spec['title']} | {route} | {terminal} |")
    lines.extend(
        [
            "",
            "**Работа по обращению:** «Согласование» → утвердить заявку → «Следующий шаг: График бригад» → сохранить параметры → «Подобрать время для этой работы» → проверить запрос и отправить агенту → «Продолжить: Согласование» → выбрать работу и утвердить → календарь → отметить начало → указать результат и подтвердить завершение. Автор видит назначение и уведомление о завершении.",
            "",
            "Если нужной специализации нет: «График бригад» → «Добавить бригаду и её смены». Для уборки используется специализация «Уборка территории». При отказе или невозможном графике работа остаётся в очереди.",
        ]
    )
    lines.extend(
        [
            "",
            "**[Function tools: что делают и где код](TOOLS.md).** Функции считают и читают данные; агент выбирает их, меняет поиск, запрашивает уточнение или готовит черновик по наблюдениям.",
            "",
            "**Чистая проверка:** `fresh-demo.cmd` создаёт новую пустую рабочую область без удаления старой истории. Модель не запускается. Обновление страницы ничего не решает автоматически.",
            "",
            "Статусы в исходном протоколе — входные факты для проверки актов, а не готовый вывод агента. Изменения применяются только после отдельного согласования человеком.",
        ]
    )
    for name, spec in SCENARIOS.items():
        lines.extend(
            [
                "",
                f'<a id="{name}"></a>',
                f"## {spec['title']}",
                "",
                SHORT_ROUTES[name],
                "",
                f"Запрос: «{QUICK_QUESTIONS[name][0][1]}»",
                "",
                "```mermaid",
                GRAPHS[name],
                "```",
            ]
        )
    (folder / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    lines = [
        "# Function tools",
        "",
        "Все функции доступны агенту через `LlmAgent(tools=tools.exposed())`. Порядок вызовов выбирает модель; вычисления и доступ к данным выполняет код.",
        "",
        "| Функция | Что делает | Код |",
        "|---|---|---|",
    ]
    for name, info in TOOL_INFO.items():
        source = source_info(name)
        lines.append(
            f"| `{name}` | {info[1]} | [Функция]({source['link']})"
            + (f", [расчёт]({source['calculation_link']})" if source.get("calculation_link") else "")
            + " |"
        )
    lines.extend(
        [
            "",
            "В приложении: **Инструменты агента** → выбрать функцию → раскрыть исходный код. В каждом сценарии тот же блок доступен рядом со схемой.",
        ]
    )
    (folder / "TOOLS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Updated eight scenario diagrams and eleven tool cards.")


if __name__ == "__main__":
    main()
