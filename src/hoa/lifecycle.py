"""Completion contracts and outcomes derived from persisted business state."""

import json

PATHS = {
    "documents": (
        "Вопрос → поиск → чтение → ответ с источником / ответ не найден.",
        "Проверены содержание и область поиска; пустая выдача не доказывает отсутствие документа.",
    ),
    "consumption": (
        "Показания → расчёт → осмотры → вывод; при запросе работ → заявка → исполнение.",
        "Есть база сравнения и ограничения. Рост и его причина разделены; созданная работа проходит общий цикл.",
    ),
    "tariffs": (
        "Реестр → статус, дата, область → оценка; уведомление → согласование → кабинет жильца.",
        "Применимость проверена либо названы недостающие данные. Согласованное уведомление доставлено.",
    ),
    "incidents": (
        "Обращение → проверка → согласование → параметры → график → назначение → начало → результат.",
        "Работа завершена с описанием результата; обращение закрыто, автор уведомлён. Возврат сохраняет задачу доработки.",
    ),
    "quotes": (
        "ТЗ и сметы → проверка полной цены и условий → рекомендация / вопросы подрядчику.",
        "Есть обоснованная рекомендация либо перечень недостающих условий. Договор автоматически не заключается.",
    ),
    "schedule": (
        "Готовые работы и смены → расчёт → черновик → выбор пунктов → утверждение → календарь → исполнение.",
        "Выбранные работы получили бригаду и время, затем результат. При невозможности причины показаны, задачи сохранены.",
    ),
    "budget": (
        "Лимит → обязательные расходы и резерв → расчёт → черновик → выбор статей → утверждённый план.",
        "Согласованные суммы видны в планах. При дефиците нет фиктивного плана; возврат сохраняет срок и причину.",
    ),
    "decisions": (
        "Решения и сроки → подтверждающие акты → вывод по каждому решению → следующий шаг.",
        "Исполнение подтверждено источником либо названы отсутствующее доказательство и требуемое действие.",
    ),
}


def run_outcome(store, run):
    def result(status, label, message, page=None, **refs):
        return {"status": status, "label": label, "message": message, "page": page, **refs}

    if run["status"] in {"queued", "running"}:
        return result("running", "Проверка выполняется", "Дождитесь завершения или откройте ход выполнения.")
    if run["status"] in {"failed", "refused"}:
        return result(
            run["status"],
            "Техническая ошибка" if run["status"] == "failed" else "Вне тематики",
            "Результаты сохранены. При необходимости исправьте запрос и повторите вручную.",
        )
    drafts = store.all("SELECT * FROM drafts WHERE run=? ORDER BY created", (run["id"],))
    for d in sorted(drafts, key=lambda d: d["status"] not in {"pending", "partial", "rejected"}):
        refs = {"draft_id": d["id"]}
        if d["status"] in {"pending", "partial"}:
            return result(
                "awaiting_approval",
                "Часть согласована; требуется решение по остальным пунктам"
                if d["status"] == "partial"
                else "Требуется решение менеджера",
                "Часть пунктов уже применена. Оставшиеся требуют отдельного решения; утверждённые назначения или суммы сохраняются."
                if d["status"] == "partial"
                else "Черновик сохранён. Выберите нужные пункты и согласуйте их; назначений или публикации до этого нет.",
                "Согласование",
                **refs,
            )
        if d["status"] == "rejected":
            return result(
                "needs_revision",
                "Возвращено на доработку",
                "Причина и срок сохранены в напоминаниях. Доработайте документ и верните на согласование.",
                "Обзор",
                **refs,
            )
        if d["status"] == "superseded":
            return result(
                "superseded",
                "Есть более новый вариант",
                "Откройте актуальный документ на согласовании.",
                "Согласование",
            )
        if d["kind"] == "ticket":
            works = store.all(
                "SELECT w.* FROM work_orders w JOIN tickets t ON t.id=w.ticket WHERE t.draft=?", (d["id"],)
            )
        elif d["kind"] == "schedule":
            works = store.all(
                "SELECT w.* FROM work_orders w JOIN assignments a ON a.house=w.house AND a.job_id=w.job_id WHERE a.draft=?",
                (d["id"],),
            )
        else:
            return result(
                "published",
                "Утверждено и опубликовано",
                "Уведомление доставлено в кабинет жильцов."
                if d["kind"] == "notice"
                else "Согласованные статьи и суммы сохранены в утверждённых планах.",
                "Планы",
                **refs,
            )
        if works:
            states = {w["status"] for w in works}
            refs["work_id"] = works[0]["id"] if len(works) == 1 else None
            for state, label, message in [
                (
                    "needs_details",
                    "Нужны параметры работы",
                    "Укажите специалиста и длительность, затем подберите время с агентом.",
                ),
                (
                    "approved",
                    "Работа готова к планированию",
                    "Запросите у агента график и утвердите его. Бригада ещё не назначена.",
                ),
                (
                    "in_progress",
                    "Работы выполняются",
                    "После проверки результата менеджер подтверждает завершение.",
                ),
                (
                    "scheduled",
                    "Бригада и время назначены",
                    "Назначения видны в календаре. Отметьте начало, затем сохраните результат работ.",
                ),
                (
                    "completed",
                    "Работы завершены",
                    "Результаты сохранены. Связанные обращения закрыты; их авторы уведомлены.",
                ),
            ]:
                if state in states:
                    return result(
                        "ready_for_planning" if state == "approved" else state,
                        label,
                        message,
                        "График бригад",
                        **refs,
                    )
    events = [
        json.loads(e["data"])
        for e in store.all(
            "SELECT data FROM events WHERE run=? AND type='tool_result' ORDER BY id", (run["id"],)
        )
    ]
    results = {e["tool"]: e["result"] for e in events}
    for tool in ["plan_maintenance", "calculate_budget"]:
        value = results.get(tool, {})
        if value.get("status") in {"INFEASIBLE", "UNKNOWN", "MODEL_INVALID"}:
            return result(
                "conditions_not_met",
                "Условия не позволяют составить план",
                "Причины показаны в результате инструмента. Измените условия и повторите расчёт; готовые работы сохраняются.",
            )
        if value.get("status") == "EMPTY":
            return result(
                "nothing_to_schedule",
                "Нет готовых неназначенных работ",
                "Уточните параметры согласованных заявок либо проверьте существующие назначения.",
                "График бригад",
            )
    if any(value.get("error") for value in results.values()):
        return result(
            "needs_clarification",
            "Требуется уточнение",
            "Откройте замечания инструмента и исправьте параметры. Сохранение черновика не подтверждено.",
        )
    searches = [e["result"] for e in events if e["tool"] == "search_documents"]
    if run.get("scenario") == "documents" and searches and not any(s.get("results") for s in searches):
        return result(
            "not_found",
            "Ответ не найден по проверенным запросам",
            "Измените формулировку, область поиска или добавьте источник. Это не доказательство отсутствия документа.",
        )
    return result(
        "analysis_complete",
        "Анализ завершён",
        "Вывод и ограничения показаны в ответе. Для работы или публикации отдельно попросите подготовить черновик.",
    )
