"""Deterministic domain operations. The LLM selects them; it never executes SQL/code."""

from __future__ import annotations

import json
from calendar import monthrange
from datetime import date, datetime, timedelta
from statistics import mean

from ortools.sat.python import cp_model

from hoa.store import Store


class Domain:
    def __init__(self, store: Store, house: str, resident: str | None = None):
        self.store, self.house, self.resident = store, house, resident

    def rows(self, kind: str) -> list[dict]:
        if kind == "crew":
            from hoa.workflow import Workflow

            return Workflow(self.store).crews(self.house)
        return self.store.records(self.house, kind)

    def overview(self) -> dict:
        return {
            "house": self.rows("house"),
            "as_of": self.store.meta("as_of"),
            "zones": self.rows("zone"),
            "dataset": self.store.meta("dataset_id"),
            "available": ["consumption", "tariffs", "notices", "quotes", "schedule", "budget", "decisions"],
        }

    def consumption(self, zone_id="all") -> dict:
        result = []
        for zone in self.rows("zone"):
            if zone_id not in {"all", zone["id"]}:
                continue
            readings = sorted(
                (r for r in self.rows("reading") if r["zone_id"] == zone["id"]), key=lambda r: r["period"]
            )
            last = readings[-1]
            baseline_rows = [
                r for r in readings[:-1] if r["status"] == "verified" and r["quantity"] is not None
            ][-3:]
            baseline = mean(r["quantity"] for r in baseline_rows) if baseline_rows else None
            valid = last["status"] == "verified" and last["quantity"] is not None
            pct = round((last["quantity"] / baseline - 1) * 100, 2) if valid and baseline else None
            result.append(
                {
                    "zone": zone["id"],
                    "period": last["period"],
                    "quantity": last["quantity"],
                    "data_status": last["status"],
                    "baseline": round(baseline, 2) if baseline is not None else None,
                    "baseline_periods": [r["period"] for r in baseline_rows],
                    "change_percent": pct,
                    "delta_kwh": round(last["quantity"] - baseline, 2)
                    if valid and baseline is not None
                    else None,
                    "flag": "insufficient_data"
                    if not valid
                    else "investigate"
                    if pct is not None and pct > 25
                    else "normal",
                    "source_id": last["source_id"],
                    "unit": last["unit"],
                }
            )
        return {
            "zones": result,
            "method": "Среднее трёх предыдущих достоверных месяцев; порог роста 25%",
            "limitation": "Рост потребления сам по себе не доказывает причину. Сопоставьте осмотры и заявки.",
            "causal_status": "Причина перерасхода НЕ доказана. Осмотр подтверждает неисправность, но не её вклад в расход. Любая связь — гипотеза до контрольного замера.",
        }

    def incidents(self, zone_id="all") -> dict:
        from hoa.workflow import Workflow

        return {
            "incidents": [r for r in self.rows("incident") if zone_id in {"all", r["zone_id"]}],
            "cases": [
                {k: c[k] for k in ["id", "text", "zone_id", "status", "work"]}
                for c in Workflow(self.store).cases(self.house, self.resident)
                if zone_id in {"all", c["zone_id"]}
            ],
            "note": "Совпадение зоны не доказывает, что сообщение относится к известному событию.",
        }

    def cost_ledger(self):
        """Display ledger: historical effective rates, never invented missing readings."""
        trusted = {r["id"] for r in self.rows("registry") if r["trusted"]}
        result = []
        for reading in self.rows("reading"):
            year, month = map(int, reading["period"][:7].split("-"))
            at = date(year, month, monthrange(year, month)[1]).isoformat()
            rates = [
                r
                for r in self.rows("regulation")
                if r["source_registry"] in trusted
                and r["status"] in {"effective", "published"}
                and r["scope"] == "common_property"
                and r["effective_from"] <= at
                and (not r["effective_to"] or at <= r["effective_to"])
            ]
            rate = rates[0] if len(rates) == 1 else None
            valid = reading["status"] == "verified" and reading["quantity"] is not None
            result.append(
                {
                    **reading,
                    "rate_rub": rate["kopecks_per_unit"] / 100 if rate else None,
                    "cost_rub": round(reading["quantity"] * rate["kopecks_per_unit"] / 100, 2)
                    if valid and rate
                    else None,
                    "tariff_source": rate["source_id"] if rate else None,
                }
            )
        return result

    def tariffs(self, at_date: str = "next_month") -> dict:
        clock = date.fromisoformat(self.store.meta("as_of"))
        target = (
            (clock.replace(day=1) + timedelta(days=32)).replace(day=1)
            if at_date == "next_month"
            else date.fromisoformat(at_date)
        )
        registries = {r["id"]: r for r in self.rows("registry")}
        included, excluded = [], []
        for r in self.rows("regulation"):
            reasons = []
            if not registries.get(r["source_registry"], {}).get("trusted"):
                reasons.append("источник вне подключённого доверенного реестра")
            if r["status"] not in {"effective", "published"}:
                reasons.append("проект, не опубликованный акт")
            if r["scope"] != "common_property":
                reasons.append("не относится к общему имуществу")
            if r["effective_from"] > target.isoformat() or (
                r["effective_to"] and r["effective_to"] < target.isoformat()
            ):
                reasons.append("не действует на выбранную дату")
            (excluded if reasons else included).append({**r, "exclusion_reasons": reasons})
        latest = self.consumption()["zones"]
        known_quantity = sum(
            r["quantity"] for r in latest if r["data_status"] == "verified" and r["quantity"] is not None
        )
        incomplete = [r["zone"] for r in latest if r["data_status"] != "verified"]
        for r in included:
            r["estimate_known_zones_rub"] = round(known_quantity * r["kopecks_per_unit"] / 100, 2)
        current = [
            r
            for r in self.rows("regulation")
            if r["status"] in {"effective", "published"}
            and registries.get(r["source_registry"], {}).get("trusted")
            and r["scope"] == "common_property"
            and r["effective_from"] <= clock.isoformat()
            and (not r["effective_to"] or clock.isoformat() <= r["effective_to"])
        ]
        comparison = None
        if len(current) == 1 and len(included) == 1:
            old_rate, new_rate = current[0]["kopecks_per_unit"], included[0]["kopecks_per_unit"]
            comparison = {
                "current_source_id": current[0]["source_id"],
                "current_rate_rub": old_rate / 100,
                "target_rate_rub": new_rate / 100,
                "change_percent": round((new_rate / old_rate - 1) * 100, 2) if old_rate else None,
                "change_known_zones_rub": round(known_quantity * (new_rate - old_rate) / 100, 2),
            }
        return {
            "target_date": target.isoformat(),
            "applicable": included,
            "excluded": excluded,
            "known_quantity_kwh": known_quantity,
            "missing_zones": incomplete,
            "comparison_to_current_date": comparison,
            "scope": "Проверка по подключённому реестру документов дома",
            "forecast": "Постоянный объём последнего месяца; неполные зоны исключены, это не весь дом"
            if incomplete
            else "Постоянный объём последнего месяца",
        }

    def compare_quotes(self) -> dict:
        scope = self.rows("scope")[0]
        result = []
        for q in self.rows("quote"):
            issues = []
            if q["materials_rub"] is None:
                issues.append("стоимость материалов неизвестна")
            if q["exclusions"]:
                issues.append("исключения: " + ", ".join(q["exclusions"]))
            if q["warranty_months"] < scope["min_warranty_months"]:
                issues.append("гарантия короче требований ТЗ")
            result.append(
                {
                    **q,
                    "total_rub": q["labor_rub"] + q["materials_rub"]
                    if q["materials_rub"] is not None
                    else None,
                    "eligible": not issues,
                    "issues": issues,
                }
            )
        return {
            "scope": scope,
            "quotes": result,
            "note": "Неизвестная цена не считается нулём; выбор подрядчика требует подтверждения.",
        }

    def schedule(self, deadline_slot: int = 0, job_ids: list[str] | None = None) -> dict:
        if not 0 <= deadline_slot <= 168:
            raise ValueError("Срок — от 0 до 168 часовых слотов")
        from hoa.workflow import Workflow

        jobs, crews = Workflow(self.store).jobs(self.house), self.rows("crew")
        booked = self.store.all("SELECT * FROM assignments WHERE house=?", (self.house,))
        if job_ids:
            by_id = {j["id"]: j for j in jobs}
            selected, pending = set(), list(dict.fromkeys(job_ids))
            assigned = {r["job_id"] for r in booked}
            while pending:
                id = pending.pop()
                if id in selected or id in assigned:
                    continue
                if id not in by_id:
                    raise ValueError("Работа не найдена или не готова к планированию: " + id)
                selected.add(id)
                pending.extend(by_id[id]["depends_on"])
            jobs = [j for j in jobs if j["id"] in selected]
        already_assigned = [
            {
                "title": r["title"],
                "starts_at": r["starts_at"],
                "ends_at": r["ends_at"],
                "reason": "Уже назначено ранее; исключено из нового расчёта",
            }
            for r in booked
        ]
        if not jobs:
            return {
                "status": "EMPTY",
                "schedule": [],
                "note": "Все известные работы уже назначены",
                "sources": ["D-CALENDAR"],
                "already_assigned": already_assigned,
            }
        horizon = max(j["deadline"] for j in jobs)
        model = cp_model.CpModel()
        starts, ends, assignments, intervals = {}, {}, {}, {c["id"]: [] for c in crews}
        for job in jobs:
            id = job["id"]
            starts[id] = model.new_int_var(0, horizon, f"start_{id}")
            ends[id] = model.new_int_var(0, horizon, f"end_{id}")
            model.add(ends[id] == starts[id] + job["duration"])
            model.add(starts[id] >= job["ready"])
            model.add(
                ends[id] <= min(job["deadline"], deadline_slot)
                if deadline_slot
                else ends[id] <= job["deadline"]
            )
            eligible = []
            for crew in crews:
                if crew["skill"] != job["skill"]:
                    continue
                selected = model.new_bool_var(f"{id}_{crew['id']}")
                assignments[id, crew["id"]] = selected
                eligible.append(selected)
                interval = model.new_optional_interval_var(
                    starts[id], job["duration"], ends[id], selected, f"int_{id}_{crew['id']}"
                )
                intervals[crew["id"]].append(interval)
                windows = []
                for i, (lo, hi) in enumerate(crew["available"]):
                    window = model.new_bool_var(f"win_{id}_{crew['id']}_{i}")
                    model.add(starts[id] >= lo).only_enforce_if(window)
                    model.add(ends[id] <= hi).only_enforce_if(window)
                    windows.append(window)
                model.add(sum(windows) == selected)
            model.add(sum(eligible) == 1)
        for job in jobs:
            for dep in job["depends_on"]:
                previous = next((r for r in booked if r["job_id"] == dep), None)
                if dep in ends:
                    model.add(starts[job["id"]] >= ends[dep])
                elif previous:
                    model.add(starts[job["id"]] >= previous["end"])
                else:
                    return {
                        "status": "INFEASIBLE",
                        "schedule": [],
                        "note": "Отсутствует предшествующая работа",
                    }
        for crew in crews:
            occupied = crew["busy"] + [[r["start"], r["end"]] for r in booked if r["crew"] == crew["id"]]
            for i, (lo, hi) in enumerate(occupied):
                intervals[crew["id"]].append(
                    model.new_interval_var(lo, hi - lo, hi, f"busy_{crew['id']}_{i}")
                )
            model.add_no_overlap(intervals[crew["id"]])
        finish = model.new_int_var(0, horizon, "finish")
        model.add_max_equality(finish, list(ends.values()))
        model.minimize(finish)
        solver = cp_model.CpSolver()
        solver.parameters.max_time_in_seconds = 3
        solver.parameters.num_search_workers = 1
        status = solver.solve(model)
        if status not in {cp_model.OPTIMAL, cp_model.FEASIBLE}:
            return {
                "status": solver.status_name(status),
                "schedule": [],
                "note": "При этих ограничениях график не найден. Нужен перенос срока, поставки или другая бригада.",
                "sources": ["D-CALENDAR", "D-JOBS"],
            }
        plan = [
            {
                "job": j["id"],
                "title": j["title"],
                "crew": next(
                    c["id"]
                    for c in crews
                    if (j["id"], c["id"]) in assignments and solver.value(assignments[j["id"], c["id"]])
                ),
                "start": solver.value(starts[j["id"]]),
                "end": solver.value(ends[j["id"]]),
            }
            for j in jobs
        ]
        origin = datetime.fromisoformat(self.store.meta("as_of") + "T08:00:00") + timedelta(days=1)
        for item in plan:
            item["starts_at"] = (origin + timedelta(hours=item["start"])).isoformat(
                timespec="minutes"
            ) + "+03:00"
            item["ends_at"] = (origin + timedelta(hours=item["end"])).isoformat(timespec="minutes") + "+03:00"
        return {
            "status": solver.status_name(status),
            "schedule": plan,
            "makespan_hours": solver.value(finish),
            "slot_origin": (date.fromisoformat(self.store.meta("as_of")) + timedelta(days=1)).isoformat()
            + " 08:00 Europe/Moscow",
            "note": "Часовые слоты. Учитываются смены, занятость, квалификация, поставка и зависимости. Это проект графика.",
            "sources": ["D-CALENDAR", "D-JOBS"],
            "already_assigned": already_assigned,
        }

    def budget(self, limit_rub: int) -> dict:
        if not 0 <= limit_rub <= 10_000_000:
            raise ValueError("Лимит бюджета — от 0 до 10 млн рублей")
        rows = self.rows("budget")
        mandatory = sum(r["cost_rub"] for r in rows if r["mandatory"])
        if mandatory > limit_rub:
            return {
                "status": "INFEASIBLE",
                "mandatory_rub": mandatory,
                "shortfall_rub": mandatory - limit_rub,
                "note": "Обязательные расходы и резерв нельзя исключить",
                "source_id": "D-BUDGET",
            }
        model = cp_model.CpModel()
        selected = [model.new_bool_var(r["id"]) for r in rows]
        for r, flag in zip(rows, selected):
            if r["mandatory"]:
                model.add(flag == 1)
        model.add(sum(r["cost_rub"] * flag for r, flag in zip(rows, selected)) <= limit_rub)
        # Priority is documented fixture data. It is not an inferred business truth.
        model.maximize(sum(r["priority"] * flag for r, flag in zip(rows, selected)))
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.max_time_in_seconds = 3
        status = solver.solve(model)
        if status not in {cp_model.OPTIMAL, cp_model.FEASIBLE}:
            return {"status": solver.status_name(status), "source_id": "D-BUDGET"}
        kept = [r for r, flag in zip(rows, selected) if solver.value(flag)]
        cost = sum(r["cost_rub"] for r in kept)
        return {
            "status": solver.status_name(status),
            "limit_rub": limit_rub,
            "total_rub": cost,
            "remaining_rub": limit_rub - cost,
            "selected": kept,
            "deferred": [r for r in rows if r not in kept],
            "source_id": "D-BUDGET",
            "method": "Максимум согласованных приоритетов при сохранении обязательных статей и резерва",
        }

    def decisions(self) -> dict:
        result = []
        for r in self.rows("decision"):
            days = (date.fromisoformat(r["due"]) - date.fromisoformat(self.store.meta("as_of"))).days
            doc = self.store.one(
                "SELECT payload FROM documents WHERE id=? AND house=?", (r["completion_doc"], self.house)
            )
            confirmed = bool(doc and json.loads(doc["payload"])["status"] == "published")
            result.append(
                {
                    **r,
                    "evidence_status": "confirmed"
                    if confirmed
                    else "closed_without_evidence"
                    if r["task_status"] == "closed"
                    else "pending",
                    "overdue": not confirmed and r["due"] < self.store.meta("as_of"),
                    "days_until_due": days,
                    "due_state": "Подтверждено"
                    if confirmed
                    else "Просрочено"
                    if days < 0
                    else "Срок сегодня; ещё не просрочено"
                    if days == 0
                    else f"До срока {days} дн.",
                }
            )
        return {"decisions": result, "note": "Закрытый статус задачи не заменяет подтверждающий акт."}
