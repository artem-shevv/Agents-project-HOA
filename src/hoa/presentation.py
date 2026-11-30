"""Readable Russian presentation; technical identifiers stay stable in storage."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

STATUS = {
    "uploaded_unverified": "Загружен пользователем; подлинность не подтверждена",
    "pending": "Ожидает согласования",
    "partial": "Согласована часть пунктов",
    "superseded": "Заменён новым вариантом",
    "PARTIAL": "Согласована часть исходного плана",
    "item_approved": "Согласован",
    "approved": "Одобрено, требуется назначение",
    "rejected": "Отклонено, нужна доработка",
    "awaiting_approval": "На согласовании",
    "needs_revision": "Нужна доработка",
    "needs_schedule": "Назначить бригаду",
    "needs_details": "Уточнить состав работ",
    "checking": "Ассистент проверяет обращение",
    "needs_review": "Требует внимания менеджера",
    "scheduled": "Назначено время выполнения",
    "in_progress": "Выполняется",
    "completed": "Выполнено",
    "done": "Готово",
    "queued": "В очереди",
    "running": "Выполняется",
    "failed": "Проверка не завершена",
    "refused": "Вопрос вне тематики ТСЖ",
    "out_of_scope": "Вопрос вне тематики ТСЖ",
    "open": "Открыто",
    "closed": "Закрыто",
    "planned": "Запланировано",
    "published": "Опубликовано",
    "effective": "Действует",
    "draft": "Проект документа",
    "verified": "Проверено",
    "missing": "Показания отсутствуют",
    "meter_replacement_incomplete": "Неполные данные при замене счётчика",
    "confirmed": "Подтверждено актом",
    "closed_without_evidence": "Нет подтверждающего акта",
    "normal": "Без существенного роста",
    "investigate": "Нужно проверить рост",
    "insufficient_data": "Недостаточно данных",
    "OPTIMAL": "Оптимальное решение",
    "FEASIBLE": "Допустимое решение",
    "INFEASIBLE": "При заданных условиях решения нет",
    "EMPTY": "Нет неназначенных работ",
    "all": "Весь дом",
    "plumber": "Сантехник",
    "electrician": "Электрик",
    "cleaner": "Уборка территории",
    "inspector": "Осмотр общего имущества",
    "common_property": "Общее имущество",
    "apartments": "Квартиры",
    "electricity": "Электроэнергия",
    "lighting": "Освещение",
    "water": "Водоснабжение",
}
KINDS = {
    "ticket": "Заявка на работы",
    "notice": "Уведомление",
    "schedule": "График работ",
    "budget": "Бюджет",
}
FIELDS = {
    "days_until_due": "Дней до срока",
    "due_state": "Состояние срока",
    "delta_kwh": "Изменение объёма, кВт·ч",
    "item_review": "Согласование пункта",
    "rate_rub": "Тариф, ₽/кВт·ч",
    "tariff_source": "Основание тарифа",
    "id": "Объект",
    "house_id": "Дом",
    "source_id": "Документ-основание",
    "zone_id": "Подъезд",
    "title": "Наименование",
    "period": "Месяц",
    "quantity": "Потребление",
    "unit": "Единица измерения",
    "meter": "Счётчик",
    "status": "Статус",
    "date": "Дата",
    "category": "Направление",
    "evidence": "Результат осмотра",
    "resource": "Ресурс",
    "kopecks_per_unit": "Копеек за единицу",
    "source_registry": "Реестр источника",
    "effective_from": "Действует с",
    "effective_to": "Действует до",
    "scope": "Область применения",
    "contractor": "Подрядчик",
    "labor_rub": "Стоимость работ, ₽",
    "materials_rub": "Материалы, ₽",
    "warranty_months": "Гарантия, месяцев",
    "exclusions": "Не включено в цену",
    "days": "Срок, дней",
    "required": "Обязательные условия",
    "min_warranty_months": "Минимальная гарантия, месяцев",
    "name": "Название",
    "skill": "Квалификация",
    "available": "Смены",
    "busy": "Занятость",
    "duration": "Продолжительность, ч",
    "ready": "Поставка / доступность с часа",
    "deadline": "Крайний час",
    "depends_on": "Предшествующие работы",
    "cost_rub": "Сумма, ₽",
    "mandatory": "Обязательная статья",
    "priority": "Приоритет",
    "due": "Срок исполнения",
    "completion_doc": "Подтверждающий акт",
    "task_status": "Статус задачи",
    "job_id": "Работа",
    "job": "Работа",
    "crew": "Бригада",
    "start": "Начало, час от начала периода",
    "end": "Окончание, час от начала периода",
    "starts_at": "Начало работ (МСК)",
    "ends_at": "Окончание работ (МСК)",
    "data_status": "Качество данных",
    "baseline": "Среднее за предыдущие месяцы",
    "change_percent": "Изменение, %",
    "flag": "Вывод проверки",
    "zone": "Подъезд",
    "baseline_periods": "Месяцы сравнения",
    "total_rub": "Итого, ₽",
    "remaining_rub": "Остаток, ₽",
    "limit_rub": "Лимит, ₽",
    "sources": "Источники",
    "evidence_status": "Подтверждение выполнения",
    "overdue": "Просрочено",
    "eligible": "Соответствует требованиям",
    "issues": "Замечания",
    "exclusion_reasons": "Причины исключения",
    "estimate_known_zones_rub": "Расход по известным показаниям, ₽",
    "score": "Смысловая близость",
    "text": "Содержание",
    "shortfall_rub": "Не хватает, ₽",
    "mandatory_rub": "Обязательные расходы, ₽",
    "target_date": "Дата расчёта",
    "note": "Примечание",
    "method": "Как рассчитано",
    "limitation": "Что ещё нужно проверить",
    "missing_zones": "Нет полных данных",
    "completion_note": "Основание завершения",
    "due_date": "Утвердить до",
    "reason": "Причина возврата",
}
DOC_NAMES = {
    "D-READINGS": "Ведомость общедомового потребления",
    "D-CALENDAR": "Смены ремонтных бригад",
    "D-JOBS": "Перечень ремонтных работ",
    "D-BUDGET": "План общедомовых расходов",
    "D-MINUTES": "Протокол общего собрания",
    "D-SCOPE": "Техническое задание на замену крана",
    "D-INSPECTION": "Акт осмотра освещения подвала",
    "D-OUTAGE": "Уведомление об отключении холодной воды",
    "D-ROOF-ACT": "Акт осмотра кровли",
    "D-ACT-OLD": "Распоряжение о действующем тарифе на электроэнергию",
    "D-ACT-NEW": "Распоряжение о новом тарифе на электроэнергию",
    "D-ACT-DRAFT": "Проект распоряжения об изменении тарифа",
    "D-ACT-FLAT": "Распоряжение о тарифе для квартир",
}


def presentation_records(rows):
    result = []
    for row in rows:
        row = dict(row)
        if "title" in row:
            row["title"] = (
                DOC_NAMES.get(row.get("source_id")) if row["kind"] == "regulation" else clean(row["title"])
            )
            row["title"] = row["title"] or clean(row.get("title", "Документ"))
        if row["kind"] == "crew":
            row["name"] = re.sub(
                r"Бригада C\d+",
                "Бригада сантехников" if row["skill"] == "plumber" else "Бригада электриков",
                row["name"],
            )
        result.append(row)
    return result


def clean(text):
    text = re.sub(r"(?im)^.*УЧЕБНЫЕ СИНТЕТИЧЕСКИЕ ДАННЫЕ.*(?:\n|$)", "", str(text))
    return re.sub(r"\b[Уу]чебн(?:ое|ого|ый|ая|ые|ую)\s+", "", text).strip()


def catalog(store, house):
    from hoa.workflow import Workflow

    result = dict(DOC_NAMES)
    result.update({c["id"]: c["name"] for c in Workflow(store).crews(house)})
    for row in store.all("SELECT id,payload FROM records WHERE house=?", (house,)):
        p = json.loads(row["payload"])
        result[row["id"]] = (
            DOC_NAMES.get(p.get("source_id"))
            if p["kind"] == "regulation"
            else clean(p.get("title") or p.get("name") or row["id"])
        )
    for row in store.all("SELECT id,payload FROM documents WHERE house=?", (house,)):
        p = json.loads(row["payload"])
        result[row["id"]] = DOC_NAMES.get(row["id"], clean(p["title"]))
    for kind in ["Q1", "Q2", "Q3"]:
        q = store.record(house, kind)
        if q:
            result[kind] = "Предложение подрядчика «" + q["contractor"] + "»"
            result["D-" + kind] = result[kind]
    for r in store.all("SELECT job_id,title FROM work_orders WHERE house=?", (house,)):
        result[r["job_id"]] = r["title"]
    return result


def readable(text, names=None):
    text = clean(text)
    names = names or {}
    for key in sorted(names, key=len, reverse=True):
        if names[key] != key:
            text = re.sub(r"(?<![\w-])" + re.escape(key) + r"(?![\w-])", lambda _: str(names[key]), text)
    return text


def value(v, names=None):
    if v is None:
        return "Нет данных"
    if isinstance(v, bool):
        return "Да" if v else "Нет"
    if isinstance(v, list):
        return "; ".join(str(value(x, names)) for x in v) if v else "Нет"
    if isinstance(v, dict):
        return "; ".join(f"{FIELDS.get(k, k)}: {value(x, names)}" for k, x in v.items())
    if isinstance(v, str):
        if v in STATUS:
            return STATUS[v]
        if re.match(r"^\d{4}-\d\d-\d\dT", v):
            return datetime.fromisoformat(v).strftime("%d.%m.%Y %H:%M")
        return readable(v, names)
    return v


def record_text(row, names=None):
    row = dict(row)
    if names and names.get("_clock"):
        origin = datetime.fromisoformat(names["_clock"] + "T08:00:00") + timedelta(days=1)
        if row.get("kind") == "crew":
            for k in ["available", "busy"]:
                row[k] = [
                    f"{(origin + timedelta(hours=lo)).strftime('%d.%m.%Y %H:%M')} — {(origin + timedelta(hours=hi)).strftime('%H:%M')}"
                    for lo, hi in row[k]
                ]
        elif row.get("kind") == "job":
            row["Доступна с"] = (origin + timedelta(hours=row.pop("ready"))).strftime("%d.%m.%Y %H:%M")
            row["Завершить до"] = (origin + timedelta(hours=row.pop("deadline"))).strftime("%d.%m.%Y %H:%M")
    return "\n".join(
        f"{FIELDS.get(k, k)}: {value(v, names)}"
        for k, v in row.items()
        if k not in {"id", "kind", "house_id", "source_id", "record_ids"}
    )


def document_text(doc, names=None):
    lines = []
    for line in clean(doc["text"]).splitlines():
        try:
            row = json.loads(line)
            lines.append(record_text(row, names) if isinstance(row, dict) else readable(line, names))
        except ValueError:
            lines.append(readable(line, names))
    return "\n\n".join(lines)
