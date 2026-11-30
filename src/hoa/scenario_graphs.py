"""Possible agent branches and a separate graph of observed execution events."""

import json

from hoa.toolbox import TOOL_INFO

GRAPHS = {
    "consumption": """flowchart LR
 Q[Вопрос] --> A[Расчёт потребления]
 A --> C{Что обнаружено?}
 C -->|Пропуски| U[Уточнить показания]
 C -->|Рост| I[Найти осмотры / прочитать акт]
 C -->|Норма| R[Ответ с данными]
 I --> H{Оснований достаточно?}
 H -->|Да| R
 H -->|Нет| D[Гипотеза / черновик осмотра]""",
    "tariffs": """flowchart LR
 Q[Вопрос и дата] --> A[Проверить акты]
 A --> C{Акт применим?}
 C -->|Нет| X[Исключить с причиной]
 C -->|Да| V{Объём известен?}
 V -->|Полностью| R[Оценка расходов]
 V -->|Частично| U[Частичная оценка / уточнение]
 X --> R""",
    "incidents": """flowchart LR
 Q[Сообщение] --> I[Найти события]
 I --> C{Есть подходящее событие?}
 C -->|Да| R[Ответ по источнику]
 C -->|Неясно| S[Поиск / чтение акта]
 S --> E{Нужен осмотр?}
 E -->|Есть основания| D[Черновик заявки]
 E -->|Мало данных| U[Вопрос жильцу]""",
    "quotes": """flowchart LR
 Q[Вопрос] --> A[Сравнить сметы с ТЗ]
 A --> C{Цена и условия полные?}
 C -->|Да| R[Обоснованная рекомендация]
 C -->|Нет| S[Прочитать ТЗ / смету]
 S --> U[Запросить недостающие условия]""",
    "schedule": """flowchart LR
 Q[Вопрос и срок] --> P[Рассчитать график]
 P --> C{Результат?}
 C -->|Возможен| A{Нужен черновик?}
 A -->|Да| D[Сохранить для согласования]
 A -->|Нет| R[Показать вариант]
 C -->|Невозможен| U[Объяснить конфликт / уточнить срок]
 C -->|Нет работ| E[Сообщить об отсутствии работ]""",
    "budget": """flowchart LR
 Q[Вопрос] --> C{Лимит известен?}
 C -->|Нет| U[Уточнить лимит]
 C -->|Да| B[Рассчитать бюджет]
 B --> F{Хватает на обязательное?}
 F -->|Нет| X[Показать дефицит]
 F -->|Да| A{Нужно сохранить?}
 A -->|Да| D[Черновик]
 A -->|Нет| R[Ответ с вариантами]""",
    "decisions": """flowchart LR
 Q[Вопрос] --> A[Проверить решения и сроки]
 A --> C{Есть подтверждающий акт?}
 C -->|Да| S[Прочитать акт]
 S --> R[Подтверждённый вывод]
 C -->|Нет| U[Запросить подтверждение / осмотр]
 A --> D{Срок прошёл?}
 D -->|Да| P[Отметить просрочку]
 D -->|Нет| N[Срок сегодня / впереди]""",
    "documents": """flowchart LR
 Q[Вопрос своими словами] --> S[Семантический поиск в Qdrant]
 S --> C{Есть подходящий источник?}
 C -->|Да| D[Прочитать документ из SQLite]
 D --> R[Ответ с основанием]
 C -->|Неясно| N[Изменить поисковую фразу]
 N --> S
 C -->|Нет данных| U[Уточнить вопрос / признать отсутствие]""",
}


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


def execution_graph(events):
    """Chronological observations only; does not invent unobserved decisions or thoughts."""
    lines = ["flowchart TD", 'n0["Запрос пользователя"]']
    previous, index = "n0", 0
    for event in events:
        kind, data = event["type"], event["data"]
        if kind == "model":
            label = "Модель выбирает следующий шаг"
        elif kind == "tool_result":
            label = TOOL_INFO.get(data.get("tool"), ("Инструмент",))[0]
            label += " · ошибка / уточнение" if data["result"].get("error") else " · получен результат"
        elif kind == "draft":
            label = "Черновик сохранён; ожидает человека"
        elif kind in {"final", "error"}:
            label = "Ответ готов" if kind == "final" else "Проверка прервана; журнал сохранён"
        else:
            continue
        index += 1
        node = "n" + str(index)
        lines.append(f"{node}[{json.dumps(label, ensure_ascii=False)}]")
        lines.append(f"{previous} --> {node}")
        previous = node
    return "\n".join(lines)
