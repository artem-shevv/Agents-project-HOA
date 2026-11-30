"""Explicit, offline fixture generator. No model calls, no runtime DB access."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import random
import re
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

from docx import Document
from faker import Faker
from openpyxl import Workbook

from hoa.presentation import DOC_NAMES, clean, presentation_records, readable, record_text

LABEL = ""


def encoded(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8")


def stable_zip(data: bytes) -> bytes:
    """Office files contain ZIP timestamps; normalize them for repeatable hashes."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in sorted(src.namelist()):
            item = zipfile.ZipInfo(name, date_time=(2020, 1, 1, 0, 0, 0))
            item.compress_type = zipfile.ZIP_DEFLATED
            content = src.read(name)
            if name == "docProps/core.xml":
                # openpyxl overrides modified during save_workbook, even when set explicitly.
                content = re.sub(
                    rb"(<dcterms:modified\b[^>]*>)[^<]*(</dcterms:modified>)",
                    rb"\g<1>2020-01-01T00:00:00Z\g<2>",
                    content,
                )
            dst.writestr(item, content)
    return out.getvalue()


def generate(seed: int, as_of: date, output: Path, *, revision: int = 3) -> Path:
    rng, fake = random.Random(seed), Faker("ru_RU")
    fake.seed_instance(seed)
    version = f"demo-v{revision}-s{seed}-{as_of.isoformat()}"
    target = output / version
    if target.exists():
        raise FileExistsError(f"Набор уже существует: {target}. Выберите другой каталог или seed.")
    public, private = target / "public", target / "private"
    (public / "documents").mkdir(parents=True)
    private.mkdir()
    month = as_of.replace(day=1)
    next_month = (month + timedelta(days=32)).replace(day=1)
    prev_month = (month - timedelta(days=1)).replace(day=1)
    rows = []

    def row(kind, id, **fields):
        item = {"id": id, "house_id": "H1", "kind": kind, **fields}
        rows.append(item)
        return item

    row(
        "house",
        "H1",
        name="ТСЖ «Тихий двор»",
        address="Ростов-на-Дону, Учебный переулок, 14",
        entrances=3,
        apartments=108,
        common_area_m2=864,
        clock=as_of.isoformat(),
    )
    for entrance in range(1, 4):
        row("zone", f"Z{entrance}", name=f"Подъезд {entrance}", resource="electricity", unit="кВт⋅ч")
        base = rng.randint(850, 1050)
        if revision >= 3:
            # Independent history preserves all existing seven months and their baseline.
            history_rng = random.Random(f"{seed}:{entrance}:history")
            for age in [8, 7]:
                period = month
                for _ in range(age):
                    period = (period - timedelta(days=1)).replace(day=1)
                row(
                    "reading",
                    f"R-{entrance}-history-{age}",
                    zone_id=f"Z{entrance}",
                    period=period.isoformat(),
                    quantity=base + history_rng.randint(-30, 30),
                    unit="кВт⋅ч",
                    meter=f"ОДПУ-Э-{entrance}",
                    status="verified",
                    source_id="D-READINGS",
                )
        for i in range(7):
            period = month
            for _ in range(6 - i):
                period = (period - timedelta(days=1)).replace(day=1)
            quantity = base + rng.randint(-30, 30)
            if i == 6 and entrance == 2:
                quantity += 620
            missing = entrance == 3 and i in {5, 6}
            row(
                "reading",
                f"R-{entrance}-{i}",
                zone_id=f"Z{entrance}",
                period=period.isoformat(),
                quantity=None if missing else quantity,
                unit="кВт⋅ч",
                meter=f"ОДПУ-Э-{entrance}",
                status="meter_replacement_incomplete"
                if missing and i == 6
                else "missing"
                if missing
                else "verified",
                source_id="D-READINGS",
            )
    row(
        "incident",
        "I-17",
        zone_id="Z2",
        date=(month + timedelta(days=10)).isoformat(),
        category="lighting",
        title="Освещение подвала горит круглосуточно",
        status="open",
        evidence="Осмотр: неисправен таймер, лампы 0.8 кВт, оценка лишней работы 22 ч/сутки.",
        source_id="D-INSPECTION",
    )
    row(
        "incident",
        "I-18",
        zone_id="Z1",
        date=as_of.isoformat(),
        category="water",
        title="Плановое отключение холодной воды",
        status="planned",
        evidence="Завтра 10:00–12:00: замена запорного крана в подвале подъезда 1.",
        source_id="D-OUTAGE",
    )
    # Same resource, competing documents: trust and dates must be checked before use.
    history_start = month
    for _ in range(8):
        history_start = (history_start - timedelta(days=1)).replace(day=1)
    for id, price, status, source, effective, scope in [
        (
            "ACT-OLD",
            650,
            "effective",
            "REGISTRY-DEMO",
            history_start if revision >= 3 else prev_month,
            "common_property",
        ),
        ("ACT-NEW", 715, "published", "REGISTRY-DEMO", next_month, "common_property"),
        ("ACT-DRAFT", 980, "draft", "NEWS-DEMO", next_month, "common_property"),
        ("ACT-FLAT", 900, "published", "REGISTRY-DEMO", next_month, "apartments"),
    ]:
        row(
            "regulation",
            id,
            title=f"Учебное распоряжение {id}: электроэнергия",
            resource="electricity",
            kopecks_per_unit=price,
            status=status,
            source_registry=source,
            effective_from=effective.isoformat(),
            effective_to=(next_month - timedelta(days=1)).isoformat() if id == "ACT-OLD" else None,
            scope=scope,
            source_id=f"D-{id}",
        )
    row(
        "registry",
        "REGISTRY-DEMO",
        trusted=True,
        title="Реестр учебного регулятора",
        note="Доверие действует только внутри синтетического стенда, не подтверждает реальное право.",
    )
    row("registry", "NEWS-DEMO", trusted=False, title="Учебная новостная лента")
    for id, contractor, labor, materials, warranty, exclusions, days in [
        ("Q1", fake.company(), 25000, None, 3, ["материалы", "вывоз отходов"], 2),
        ("Q2", fake.company(), 33000, 12000, 24, [], 4),
        ("Q3", fake.company(), 37000, 14000, 36, [], 7),
    ]:
        row(
            "quote",
            id,
            title="Замена запорного крана и обвязки",
            contractor=contractor,
            labor_rub=labor,
            materials_rub=materials,
            warranty_months=warranty,
            exclusions=exclusions,
            days=days,
            source_id=f"D-{id}",
        )
    row(
        "scope",
        "SCOPE-1",
        title="Замена крана в подвале подъезда 1",
        required=["материалы", "вывоз отходов"],
        min_warranty_months=12,
        source_id="D-SCOPE",
    )
    # Slots are one-hour intervals from 08:00 on the next working demo day.
    for id, skill, shifts, busy in [
        ("C1", "plumber", [[0, 8], [24, 32]], [[3, 4]]),
        ("C2", "electrician", [[2, 8], [24, 32]], [[5, 6]]),
        ("C3", "plumber", [[24, 32]], []),
    ]:
        row(
            "crew",
            id,
            name=f"Бригада {id} · {fake.last_name()}",
            skill=skill,
            available=shifts,
            busy=busy,
            source_id="D-CALENDAR",
        )
    for id, title, skill, duration, ready, deadline, deps in [
        ("J1", "Проверка стояка", "plumber", 2, 1, 8, []),
        ("J2", "Замена крана", "plumber", 2, 1, 8, ["J1"]),
        ("J3", "Ремонт таймера подвала", "electrician", 2, 2, 8, []),
        ("J4", "Сложный ремонт после поставки", "plumber", 3, 26, 32, ["J2"]),
    ]:
        row(
            "job",
            id,
            title=title,
            skill=skill,
            duration=duration,
            ready=ready,
            deadline=deadline,
            depends_on=deps,
            source_id="D-JOBS",
        )
    for id, title, cost, mandatory, utility in [
        ("B1", "Коммунальные ресурсы общего имущества", 60000, True, 0),
        ("B2", "Обязательное обслуживание лифтов", 40000, True, 0),
        ("B3", "Ремонт освещения подвала", 30000, False, 10),
        ("B4", "Окраска ограждения", 20000, False, 3),
        ("B5", "Резерв на аварии", 25000, True, 0),
    ]:
        row(
            "budget",
            id,
            title=title,
            cost_rub=cost,
            mandatory=mandatory,
            priority=utility,
            source_id="D-BUDGET",
        )
    row(
        "decision",
        "DEC-1",
        title="Заменить кран до конца месяца",
        due=as_of.isoformat(),
        task_status="closed",
        job_id="J2",
        completion_doc=None,
        source_id="D-MINUTES",
    )
    row(
        "decision",
        "DEC-2",
        title="Провести осмотр кровли",
        due=as_of.isoformat(),
        task_status="closed",
        completion_doc="D-ROOF-ACT",
        source_id="D-MINUTES",
    )
    row(
        "decision",
        "DEC-3",
        title="Восстановить автоматику освещения",
        due=next_month.isoformat(),
        task_status="open",
        job_id="J3",
        completion_doc=None,
        source_id="D-MINUTES",
    )
    rows = presentation_records(rows)
    names = {r["id"]: r.get("title") or r.get("name") or r["id"] for r in rows}
    names.update(DOC_NAMES)
    names["_clock"] = as_of.isoformat()
    for r in rows:
        if r["kind"] == "quote":
            names[r["id"]] = names[r["source_id"]] = "Предложение подрядчика «" + r["contractor"] + "»"
    docs = []

    def document(id, title, text, *, format="docx", status="published", record_ids=None):
        title = names.get(id, clean(title))
        fragments = []
        for line in text.splitlines():
            try:
                item = json.loads(line)
                fragments.append(record_text(item, names))
            except ValueError:
                fragments.append(readable(line, names))
        text = "\n".join(fragments)
        path = Path("documents") / f"{id}.{format}"
        stamp = datetime.combine(as_of, datetime.min.time())
        bio = io.BytesIO()
        if format == "docx":
            doc = Document()
            doc.core_properties.created = stamp
            doc.core_properties.modified = stamp
            doc.core_properties.author = "HOA demo generator"
            doc.add_heading(title, 0)
            for line in text.splitlines():
                doc.add_paragraph(line)
            doc.save(bio)
        else:
            wb = Workbook()
            wb.properties.created = stamp
            wb.properties.modified = stamp
            ws = wb.active
            ws.title = "Данные"
            ws.append([title])
            for line in text.splitlines():
                ws.append([line])
            wb.save(bio)
        blob = stable_zip(bio.getvalue())
        (public / path).write_bytes(blob)
        docs.append(
            dict(
                id=id,
                house_id="H1",
                title=title,
                text=text,
                file=path.as_posix(),
                sha256=hashlib.sha256(blob).hexdigest(),
                status=status,
                record_ids=record_ids or [],
            )
        )

    def text_for(kind):
        return "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows if r["kind"] == kind)

    for id, title, kind, fmt in [
        ("D-READINGS", "Ведомость общедомового потребления по подъездам", "reading", "xlsx"),
        ("D-CALENDAR", "Смены, занятость и квалификация ремонтных бригад", "crew", "xlsx"),
        ("D-JOBS", "Ремонтные работы, поставки и зависимости", "job", "xlsx"),
        ("D-BUDGET", "План общедомовых расходов и обязательный резерв", "budget", "xlsx"),
        ("D-MINUTES", "Протокол собрания: решения и задачи", "decision", "docx"),
        ("D-SCOPE", "Техническое задание на замену крана", "scope", "docx"),
    ]:
        document(id, title, text_for(kind), format=fmt)
    for r in rows:
        if r["kind"] in {"regulation", "quote", "incident"}:
            document(
                r["source_id"],
                r["title"],
                json.dumps(r, ensure_ascii=False, sort_keys=True),
                status=r.get("status", "published"),
                record_ids=[r["id"]],
            )
    document(
        "D-ROOF-ACT",
        "Акт осмотра кровли",
        "DEC-2. Осмотр выполнен. Подписано комиссией. Дефектов не обнаружено.",
    )
    data = dict(
        schema_version=1,
        dataset_id=version,
        seed=seed,
        as_of=as_of.isoformat(),
        label=LABEL,
        records=rows,
        documents=docs,
    )
    if revision == 2:
        data["presentation_of"] = f"demo-v1-s{seed}-{as_of.isoformat()}"
    (public / "dataset.json").write_bytes(encoded(data))
    manifest = {
        p.relative_to(public).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(public.rglob("*"))
        if p.is_file()
    }
    (public / "manifest.json").write_bytes(encoded(manifest))
    oracle = {
        "dataset_id": version,
        "cases": [
            {
                "scenario": "consumption",
                "query": "Почему выросло общедомовое потребление в подъезде 2?",
                "expected": {"zone": "Z2", "hypothesis": "I-17", "causality": "requires_confirmation"},
            },
            {
                "scenario": "tariffs",
                "query": "Как изменится стоимость общедомовой электроэнергии в следующем месяце?",
                "expected": {
                    "applicable": "ACT-NEW",
                    "excluded": ["ACT-DRAFT", "ACT-FLAT"],
                    "delta_percent": 10,
                },
            },
            {
                "scenario": "resident_notice",
                "query": "В подъезде 1 завтра не будет холодной воды?",
                "expected": {"incident": "I-18"},
            },
            {
                "scenario": "quotes",
                "query": "Сравни предложения на замену крана",
                "expected": {"incomplete": "Q1", "eligible": ["Q2", "Q3"]},
            },
            {
                "scenario": "schedule",
                "query": "Составь график всех ремонтных работ",
                "expected": {"feasible": True},
            },
            {
                "scenario": "budget",
                "query": "План расходов на 155000 рублей",
                "expected": {"mandatory": ["B1", "B2", "B5"], "optional": ["B3"]},
            },
            {
                "scenario": "decisions",
                "query": "Какие решения собрания подтверждены актами?",
                "expected": {"unconfirmed": "DEC-1", "confirmed": "DEC-2"},
            },
        ],
    }
    (private / "oracle.json").write_bytes(encoded(oracle))
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 11, 29))
    parser.add_argument("--output", type=Path, default=Path("generated"))
    args = parser.parse_args()
    print(generate(args.seed, args.as_of, args.output).resolve())


if __name__ == "__main__":
    main()
