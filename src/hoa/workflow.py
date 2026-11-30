"""Persistent business lifecycle: a rejection never deletes the underlying obligation."""

from __future__ import annotations

import json
import time
from datetime import date, datetime, timedelta, timezone

from hoa.store import dump, uid


class Workflow:
    def __init__(self, store):
        self.store = store

    def init(self):
        with self.store.connection() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS cases (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, resident TEXT NOT NULL, run TEXT UNIQUE NOT NULL,
              text TEXT NOT NULL, zone_id TEXT NOT NULL, status TEXT NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS obligations (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, scope TEXT NOT NULL, kind TEXT NOT NULL,
              title TEXT NOT NULL, due_date TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
              draft TEXT NOT NULL, UNIQUE(house,scope));
            CREATE TABLE IF NOT EXISTS work_orders (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, case_id TEXT, ticket TEXT UNIQUE NOT NULL,
              job_id TEXT UNIQUE NOT NULL, title TEXT NOT NULL, zone_id TEXT NOT NULL, skill TEXT,
              duration INTEGER NOT NULL, status TEXT NOT NULL, completion_note TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS assignments (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, job_id TEXT NOT NULL, title TEXT NOT NULL,
              crew TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
              starts_at TEXT NOT NULL, ends_at TEXT NOT NULL, draft TEXT NOT NULL,
              UNIQUE(house,job_id));
            CREATE TABLE IF NOT EXISTS notifications (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, recipient TEXT NOT NULL, title TEXT NOT NULL,
              body TEXT NOT NULL, event_key TEXT UNIQUE NOT NULL, created REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS case_runs (
              case_id TEXT NOT NULL, run TEXT UNIQUE NOT NULL, PRIMARY KEY(case_id,run));
            CREATE TABLE IF NOT EXISTS crew_resources (
              id TEXT PRIMARY KEY, house TEXT NOT NULL, payload TEXT NOT NULL);
            INSERT OR IGNORE INTO case_runs SELECT id,run FROM cases;
            """)

    def clock(self):
        return date.fromisoformat(self.store.meta("as_of") or date.today().isoformat())

    def crews(self, house):
        return self.store.records(house, "crew") + [
            json.loads(r["payload"])
            for r in self.store.all("SELECT payload FROM crew_resources WHERE house=? ORDER BY id", (house,))
        ]

    def add_crew(self, house, actor, name, skill, shifts):
        if not 3 <= len(name.strip()) <= 160 or skill not in {
            "electrician",
            "plumber",
            "cleaner",
            "inspector",
        }:
            raise ValueError("Укажите название и поддерживаемую специализацию бригады")
        origin = datetime.combine(self.clock() + timedelta(days=1), datetime.min.time()).replace(
            hour=8, tzinfo=timezone(timedelta(hours=3))
        )
        windows = []
        if not 1 <= len(shifts) <= 14:
            raise ValueError("Укажите от 1 до 14 смен")
        for shift in shifts:
            start, end = (datetime.fromisoformat(shift[k]) for k in ["starts_at", "ends_at"])
            if start.tzinfo is None or end.tzinfo is None:
                raise ValueError("Время смены должно содержать часовой пояс")
            lo, hi = (start - origin).total_seconds() / 3600, (end - origin).total_seconds() / 3600
            if not lo.is_integer() or not hi.is_integer() or not 0 <= lo < hi <= 168:
                raise ValueError("Смены задаются целыми часами в пределах недели от начала планирования")
            windows.append([int(lo), int(hi)])
        windows.sort()
        if any(a[1] > b[0] for a, b in zip(windows, windows[1:])):
            raise ValueError("Смены бригады пересекаются")
        crew = {
            "id": "crew-" + uid(),
            "house_id": house,
            "kind": "crew",
            "name": name.strip(),
            "skill": skill,
            "available": windows,
            "busy": [],
            "origin": "management_entry",
        }
        with self.store.connection() as db:
            db.execute("INSERT INTO crew_resources VALUES(?,?,?)", (crew["id"], house, dump(crew)))
            db.execute(
                "INSERT INTO audit(actor,action,entity,created) VALUES(?,?,?,?)",
                (actor, "crew_created", crew["id"], time.time()),
            )
        return crew

    def _ensure_scheduled_work(self, db, house, assignment):
        work = db.execute(
            "SELECT * FROM work_orders WHERE house=? AND job_id=?", (house, assignment["job_id"])
        ).fetchone()
        if work:
            return dict(work)
        job = self.store.record(house, assignment["job_id"])
        if not job or job["kind"] != "job":
            return None
        # Planned jobs have their own origin reference, without fabricating a resident ticket.
        id = uid()
        db.execute(
            "INSERT INTO work_orders VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                id,
                house,
                None,
                "source-job:" + house + ":" + job["id"],
                job["id"],
                job["title"],
                job.get("zone_id", "all"),
                job["skill"],
                job["duration"],
                "scheduled",
                "",
            ),
        )
        return dict(db.execute("SELECT * FROM work_orders WHERE id=?", (id,)).fetchone())

    def create_case(self, house, resident, run, text, zone_id="all"):
        with self.store.connection() as db:
            db.execute(
                "INSERT OR IGNORE INTO cases VALUES(?,?,?,?,?,?,'checking',?)",
                (uid(), house, resident, run, text, zone_id, time.time()),
            )
            case = dict(db.execute("SELECT * FROM cases WHERE run=?", (run,)).fetchone())
            db.execute("INSERT OR IGNORE INTO case_runs VALUES(?,?)", (case["id"], run))
            return case

    def attach_draft(self, db, draft):
        payload = json.loads(draft["payload"]) if isinstance(draft["payload"], str) else draft["payload"]
        kind = draft["kind"]
        if draft["status"] == "superseded":
            return
        period = self.clock().strftime("%Y-%m")
        scope = f"{kind}:{period}" if kind in {"budget", "schedule"} else f"{kind}:{draft['run']}"
        title = {
            "budget": "Утвердить общедомовой бюджет",
            "schedule": "Утвердить график ремонтных работ",
            "ticket": "Рассмотреть заявку на работы",
            "notice": "Согласовать уведомление жильцам",
        }[kind]
        status = {
            "pending": "awaiting_approval",
            "partial": "awaiting_approval",
            "rejected": "needs_revision",
            "approved": "done",
        }[draft["status"]]
        due = (self.clock() + timedelta(days=7 if kind == "budget" else 2)).isoformat()
        existing = db.execute(
            "SELECT * FROM obligations WHERE house=? AND scope=?", (draft["house"], scope)
        ).fetchone()
        if existing and existing["draft"] == draft["id"]:
            return
        if existing:
            db.execute(
                "UPDATE drafts SET status='superseded' WHERE id=? AND status IN ('pending','partial')",
                (existing["draft"],),
            )
        db.execute(
            """INSERT INTO obligations VALUES(?,?,?,?,?,?,?,'',?)
            ON CONFLICT(house,scope) DO UPDATE SET draft=excluded.draft,status=excluded.status""",
            (uid(), draft["house"], scope, kind, title, due, status, draft["id"]),
        )
        case = db.execute(
            "SELECT * FROM cases WHERE run=? AND house=?", (draft["run"], draft["house"])
        ).fetchone()
        if case and kind == "ticket":
            payload["case_id"] = case["id"]
            payload["zone_id"] = case["zone_id"]
            db.execute("UPDATE drafts SET payload=? WHERE id=?", (dump(payload), draft["id"]))
            if draft["status"] != "approved":
                db.execute(
                    "UPDATE cases SET status=? WHERE id=?",
                    (
                        "awaiting_approval" if draft["status"] == "pending" else "revision_required",
                        case["id"],
                    ),
                )

    def reconcile(self):
        """Backfill old drafts/tickets once, preserving users' decisions and stored payloads."""
        with self.store.connection() as db:
            import re

            for run in db.execute(
                "SELECT r.*,u.house FROM runs r JOIN users u ON u.id=r.owner WHERE r.mode='notice' AND NOT EXISTS(SELECT 1 FROM case_runs cr WHERE cr.run=r.id)"
            ).fetchall():
                match = re.search(r"подъезд\w*\s*(\d)", run["prompt"], re.I)
                zone = "Z" + match.group(1) if match else "all"
                db.execute(
                    "INSERT OR IGNORE INTO cases VALUES(?,?,?,?,?,?,'checking',?)",
                    (uid(), run["house"], run["owner"], run["id"], run["prompt"], zone, run["created"]),
                )
                linked = db.execute("SELECT id FROM cases WHERE run=?", (run["id"],)).fetchone()
                if linked:
                    db.execute("INSERT OR IGNORE INTO case_runs VALUES(?,?)", (linked["id"], run["id"]))
            for item in db.execute("SELECT * FROM drafts ORDER BY created,id").fetchall():
                self.attach_draft(db, dict(item))
            for ticket in db.execute("SELECT * FROM tickets").fetchall():
                if not db.execute("SELECT 1 FROM work_orders WHERE ticket=?", (ticket["id"],)).fetchone():
                    linked = db.execute(
                        "SELECT payload FROM drafts WHERE id=?", (ticket["draft"],)
                    ).fetchone()
                    p = json.loads(linked["payload"] if linked else ticket["payload"])
                    db.execute("UPDATE tickets SET payload=? WHERE id=?", (dump(p), ticket["id"]))
                    db.execute(
                        "INSERT INTO work_orders VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            uid(),
                            ticket["house"],
                            p.get("case_id"),
                            ticket["id"],
                            "work-" + ticket["id"],
                            p.get("title", "Работы по заявке"),
                            p.get("zone_id", "all"),
                            None,
                            1,
                            "needs_details",
                            "",
                        ),
                    )
                    db.execute("UPDATE cases SET status='approved' WHERE id=?", (p.get("case_id"),))
                    db.execute(
                        "INSERT OR IGNORE INTO obligations VALUES(?,?,?,?,?,?,?,'',?)",
                        (
                            uid(),
                            ticket["house"],
                            "schedule-ticket:" + ticket["id"],
                            "schedule",
                            "Уточнить работу и назначить бригаду: " + p.get("title", "Заявка"),
                            (self.clock() + timedelta(days=2)).isoformat(),
                            "needs_schedule",
                            ticket["draft"],
                        ),
                    )
            if not db.execute("SELECT 1 FROM metadata WHERE key='workflow_migration_v2'").fetchone():
                for published in db.execute(
                    "SELECT p.* FROM publications p JOIN drafts d ON d.id=p.draft ORDER BY d.created DESC"
                ).fetchall():
                    p = json.loads(published["payload"])
                    if p.get("action_kind") == "notice":
                        self.notify(
                            db, published["house"], "*", p["title"], p["body"], "notice:" + published["draft"]
                        )
                    plan = p.get("validated_plan", {})
                    if (
                        "schedule" not in plan
                        or db.execute(
                            "SELECT 1 FROM assignments WHERE draft=?", (published["draft"],)
                        ).fetchone()
                    ):
                        continue
                    try:
                        selected = self._validate_plan(db, published["house"], plan)
                    except ValueError:
                        continue
                    origin = datetime.fromisoformat(self.clock().isoformat() + "T08:00:00+03:00") + timedelta(
                        days=1
                    )
                    for job, a in selected.items():
                        db.execute(
                            "INSERT INTO assignments VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (
                                uid(),
                                published["house"],
                                job,
                                a["title"],
                                a["crew"],
                                a["start"],
                                a["end"],
                                (origin + timedelta(hours=a["start"])).isoformat(),
                                (origin + timedelta(hours=a["end"])).isoformat(),
                                published["draft"],
                            ),
                        )
                db.execute("INSERT INTO metadata VALUES('workflow_migration_v2','true')")
            for assignment in db.execute("SELECT * FROM assignments").fetchall():
                self._ensure_scheduled_work(db, assignment["house"], dict(assignment))

    @staticmethod
    def notify(db, house, recipient, title, body, key):
        db.execute(
            "INSERT OR IGNORE INTO notifications VALUES(?,?,?,?,?,?,?)",
            (uid(), house, recipient, title, body, key, time.time()),
        )

    def obligations(self, house):
        rows = self.store.all(
            "SELECT * FROM obligations WHERE house=? AND status<>? ORDER BY due_date,title", (house, "done")
        )
        for row in rows:
            row["needs_details"] = False
            if row["scope"].startswith("schedule-ticket:"):
                work = self.store.one(
                    "SELECT status FROM work_orders WHERE ticket=? AND house=?",
                    (row["scope"].split(":", 1)[1], house),
                )
                row["needs_details"] = bool(work and work["status"] == "needs_details")
            draft = self.store.one("SELECT payload FROM drafts WHERE id=? AND house=?", (row["draft"], house))
            payload = json.loads(draft["payload"]) if draft else {}
            limit = payload.get("validated_plan", {}).get("limit_rub")
            row["suggested_prompt"] = f"{row['title']}. Подготовь новый черновик к {row['due_date']}. "
            if limit is not None:
                row["suggested_prompt"] += f"В предыдущем варианте лимит был {limit} рублей. "
            row["suggested_prompt"] += "Требуемая доработка: " + (
                row["reason"] or "перепроверь основания и расчёт"
            )
        return rows

    def reopen(self, draft_id, house):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM drafts WHERE id=? AND house=?", (draft_id, house)).fetchone()
            if not row:
                raise KeyError(draft_id)
            if row["status"] == "approved":
                raise ValueError("Утверждённый документ нельзя вернуть в черновики")
            payload = json.loads(row["payload"])
            payload.pop("rejected_items", None)
            db.execute("UPDATE drafts SET payload=? WHERE id=?", (dump(payload), draft_id))
            db.execute("UPDATE drafts SET status='pending' WHERE id=?", (draft_id,))
            db.execute(
                "UPDATE obligations SET status='awaiting_approval' WHERE draft=? AND house=?",
                (draft_id, house),
            )
            db.execute(
                "UPDATE cases SET status='awaiting_approval' WHERE run=? AND house=?", (row["run"], house)
            )
            return {"id": draft_id, "status": "pending"}

    def jobs(self, house):
        assigned = {
            r["job_id"] for r in self.store.all("SELECT job_id FROM assignments WHERE house=?", (house,))
        }
        base = [j for j in self.store.records(house, "job") if j["id"] not in assigned]
        for row in self.work_orders(house):
            if row["status"] == "approved" and row["job_id"] not in assigned:
                base.append(
                    {
                        "id": row["job_id"],
                        "title": row["title"],
                        "skill": row["skill"],
                        "duration": row["duration"],
                        "ready": 0,
                        "deadline": 32,
                        "depends_on": [],
                        "source_id": "D-JOBS",
                    }
                )
        return base

    def work_orders(self, house):
        return self.store.all(
            """SELECT w.*,a.crew,a.starts_at,a.ends_at FROM work_orders w LEFT JOIN assignments a
            ON a.job_id=w.job_id AND a.house=w.house WHERE w.house=? ORDER BY w.rowid DESC""",
            (house,),
        )

    def cases(self, house, resident=None):
        rows = self.store.all(
            "SELECT * FROM cases WHERE house=?"
            + (" AND resident=?" if resident else "")
            + " ORDER BY created DESC",
            (house, resident) if resident else (house,),
        )
        for row in rows:
            row["work"] = self.store.one(
                """SELECT w.*,a.crew,a.starts_at,a.ends_at FROM work_orders w LEFT JOIN assignments a
                ON a.house=w.house AND a.job_id=w.job_id WHERE w.case_id=?""",
                (row["id"],),
            )
            run = self.store.one("SELECT status,answer,error FROM runs WHERE id=?", (row["run"],))
            row["agent"] = run
            if row["work"] and row["work"]["crew"]:
                crew = next((c for c in self.crews(house) if c["id"] == row["work"]["crew"]), None)
                row["work"]["crew_name"] = crew["name"] if crew else "Назначенная бригада"
            if row["status"] == "checking" and run and run["status"] in {"failed", "refused", "done"}:
                row["status"] = "needs_review" if run["status"] != "refused" else "out_of_scope"
        return rows

    def calendar(self, house):
        origin = datetime.fromisoformat(self.clock().isoformat() + "T08:00:00+03:00") + timedelta(days=1)
        crews = self.crews(house)
        shifts, unavailable = [], []
        for c in crews:
            for lo, hi in c["available"]:
                shifts.append(
                    {
                        "crew": c["id"],
                        "name": c["name"],
                        "skill": c["skill"],
                        "starts_at": (origin + timedelta(hours=lo)).isoformat(),
                        "ends_at": (origin + timedelta(hours=hi)).isoformat(),
                        "kind": "Смена",
                    }
                )
            for lo, hi in c["busy"]:
                unavailable.append(
                    {
                        "crew": c["id"],
                        "name": c["name"],
                        "starts_at": (origin + timedelta(hours=lo)).isoformat(),
                        "ends_at": (origin + timedelta(hours=hi)).isoformat(),
                        "kind": "Занято / перерыв",
                    }
                )
        return {
            "planning_origin": origin.isoformat(),
            "crews": crews,
            "shifts": shifts,
            "unavailable": unavailable,
            "assignments": self.store.all(
                """SELECT a.*,w.status,w.completion_note FROM assignments a LEFT JOIN work_orders w
                ON w.house=a.house AND w.job_id=a.job_id WHERE a.house=? ORDER BY a.starts_at""",
                (house,),
            ),
            "jobs": self.jobs(house),
        }

    def notifications(self, house, resident):
        result = self.store.all(
            "SELECT * FROM notifications WHERE house=? AND recipient IN (?,?) ORDER BY created DESC",
            (house, resident, "*"),
        )
        for row in self.store.records(house, "incident"):
            if row["status"] == "planned":
                result.append(
                    {
                        "id": "outage-" + row["id"],
                        "title": row["title"],
                        "body": row["evidence"],
                        "zone_id": row["zone_id"],
                        "created": row["date"],
                    }
                )
        return result

    def _validate_plan(self, db, house, plan):
        if plan.get("status") not in {"OPTIMAL", "FEASIBLE"} or not plan.get("schedule"):
            raise ValueError("Нет допустимого графика для утверждения")
        jobs = {j["id"]: j for j in self.jobs(house)}
        crews = {c["id"]: c for c in self.crews(house)}
        known = {
            r["job_id"]: dict(r) for r in db.execute("SELECT * FROM assignments WHERE house=?", (house,))
        }
        selected = {a["job"]: a for a in plan["schedule"]}
        if len(selected) != len(plan["schedule"]):
            raise ValueError("Работа повторяется в графике")
        for id, a in selected.items():
            if id not in jobs or a["crew"] not in crews:
                raise ValueError("График устарел: работа уже назначена или бригада отсутствует")
            j, c = jobs[id], crews[a["crew"]]
            lo, hi = a["start"], a["end"]
            if not isinstance(lo, int) or not isinstance(hi, int) or hi - lo != j["duration"]:
                raise ValueError("Неверная длительность работы")
            if c["skill"] != j["skill"] or lo < j["ready"] or hi > j["deadline"]:
                raise ValueError("Нарушены квалификация, поставка или срок")
            if not any(s <= lo and hi <= e for s, e in c["available"]):
                raise ValueError("Работа вне смены бригады")
            busy = c["busy"] + [[r["start"], r["end"]] for r in known.values() if r["crew"] == c["id"]]
            busy += [[r["start"], r["end"]] for k, r in selected.items() if k != id and r["crew"] == c["id"]]
            if any(lo < end and start < hi for start, end in busy):
                raise ValueError("Пересечение работ или перерыва бригады")
            for dep in j["depends_on"]:
                predecessor = selected.get(dep) or known.get(dep)
                if not predecessor or lo < predecessor["end"]:
                    raise ValueError("Нарушена зависимость работ")
        return selected

    def decide(
        self, id, house, actor, approve, *, reason="", due_date=None, work_spec=None, selected_items=None
    ):
        if due_date:
            date.fromisoformat(due_date)
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM drafts WHERE id=? AND house=?", (id, house)).fetchone()
            if not row:
                raise KeyError(id)
            if row["status"] not in {"pending", "partial"}:
                return dict(row)
            p = json.loads(row["payload"])
            plan = p.get("validated_plan", {})
            item_key = "schedule" if row["kind"] == "schedule" else "selected"
            rows = plan.get(item_key, []) if row["kind"] in {"budget", "schedule"} else []
            key = "job" if row["kind"] == "schedule" else "id"
            all_ids = {r[key] for r in rows}
            approved = set(p.get("approved_items", []))
            rejected = set(p.get("rejected_items", []))
            chosen = set(selected_items) if selected_items is not None else all_ids - approved - rejected
            if selected_items is not None and (not chosen or not chosen <= all_ids):
                raise ValueError("Выберите существующие пункты этого документа")
            fresh = chosen - approved - rejected
            if rows and not fresh:
                return {"id": id, "status": row["status"]}
            chosen_plan = {**plan, item_key: [r for r in rows if r[key] in fresh]}
            selected = (
                self._validate_plan(db, house, chosen_plan) if approve and row["kind"] == "schedule" else None
            )
            status = "approved" if approve else "rejected"
            publication_payload = p
            if rows:
                (approved if approve else rejected).update(fresh)
                p.update(approved_items=sorted(approved), rejected_items=sorted(rejected))
                remaining = all_ids - approved - rejected
                status = "partial" if remaining else "rejected" if rejected else "approved"
                approved_rows = [r for r in rows if r[key] in approved]
                published_plan = {**plan, item_key: approved_rows}
                if approved != all_ids:
                    published_plan["status"] = "PARTIAL"
                if row["kind"] == "budget":
                    total = sum(r["cost_rub"] for r in approved_rows)
                    published_plan.update(
                        total_rub=total,
                        remaining_rub=plan["limit_rub"] - total,
                        deferred=[r for r in rows if r[key] not in approved] + plan.get("deferred", []),
                    )
                publication_payload = {
                    **p,
                    "validated_plan": published_plan,
                    "partial_approval": approved != all_ids,
                    "body": "Согласованы только явно выбранные пункты. Остальные требуют отдельного решения.",
                }
                db.execute("UPDATE drafts SET payload=? WHERE id=?", (dump(p), id))
                for item in sorted(fresh):
                    db.execute(
                        "INSERT INTO audit(actor,action,entity,created) VALUES(?,?,?,?)",
                        (
                            actor,
                            "approved_item" if approve else "rejected_item",
                            id + ":" + item,
                            time.time(),
                        ),
                    )
            if approve:
                table = "tickets" if row["kind"] == "ticket" else "publications"
                target = uid()
                db.execute(
                    f"""INSERT INTO {table} VALUES(?,?,?,?)
                           ON CONFLICT(draft) DO UPDATE SET payload=excluded.payload""",
                    (target, house, dump(publication_payload), id),
                )
                if row["kind"] == "ticket":
                    spec = work_spec or {}
                    skill = spec.get("skill")
                    if skill and skill not in {c["skill"] for c in self.crews(house)}:
                        raise ValueError("Нет бригад с такой квалификацией")
                    duration = spec.get("duration", 1)
                    if not isinstance(duration, int) or not 1 <= duration <= 8:
                        raise ValueError("Длительность должна быть от 1 до 8 часов")
                    zone = spec.get("zone_id", p.get("zone_id", "all"))
                    if zone not in {"all"} | {z["id"] for z in self.store.records(house, "zone")}:
                        raise ValueError("Подъезд не найден")
                    db.execute(
                        "INSERT INTO work_orders VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            uid(),
                            house,
                            p.get("case_id"),
                            target,
                            "work-" + target,
                            p["title"],
                            zone,
                            skill,
                            duration,
                            "approved" if skill else "needs_details",
                            "",
                        ),
                    )
                    db.execute(
                        "UPDATE cases SET status='approved' WHERE id=? AND house=?", (p.get("case_id"), house)
                    )
                    db.execute(
                        "INSERT OR IGNORE INTO obligations VALUES(?,?,?,?,?,?,?,'',?)",
                        (
                            uid(),
                            house,
                            "schedule-ticket:" + target,
                            "schedule",
                            "Назначить бригаду: " + p["title"],
                            (self.clock() + timedelta(days=2)).isoformat(),
                            "needs_schedule",
                            id,
                        ),
                    )
                if selected:
                    origin = datetime.fromisoformat(self.clock().isoformat() + "T08:00:00+03:00") + timedelta(
                        days=1
                    )
                    for job, a in selected.items():
                        begin, end = (
                            (origin + timedelta(hours=a["start"])).isoformat(),
                            (origin + timedelta(hours=a["end"])).isoformat(),
                        )
                        db.execute(
                            "INSERT INTO assignments VALUES(?,?,?,?,?,?,?,?,?,?)",
                            (uid(), house, job, a["title"], a["crew"], a["start"], a["end"], begin, end, id),
                        )
                        w = self._ensure_scheduled_work(db, house, {"job_id": job})
                        if w:
                            db.execute("UPDATE work_orders SET status='scheduled' WHERE id=?", (w["id"],))
                            db.execute("UPDATE cases SET status='scheduled' WHERE id=?", (w["case_id"],))
                            db.execute(
                                "UPDATE obligations SET status='done' WHERE house=? AND scope=?",
                                (house, "schedule-ticket:" + w["ticket"]),
                            )
                            c = db.execute("SELECT * FROM cases WHERE id=?", (w["case_id"],)).fetchone()
                            if c:
                                crew = next(x["name"] for x in self.crews(house) if x["id"] == a["crew"])
                                self.notify(
                                    db,
                                    house,
                                    c["resident"],
                                    "Работы по обращению назначены",
                                    f"{a['title']}. {crew}. {begin} — {end}.",
                                    "schedule:" + job,
                                )
                if row["kind"] == "notice":
                    self.notify(db, house, "*", p["title"], p["body"], "notice:" + id)
            db.execute("UPDATE drafts SET status=? WHERE id=?", (status, id))
            db.execute(
                """UPDATE obligations SET status=?,reason=?,due_date=COALESCE(?,due_date)
                WHERE draft=? AND house=? AND scope NOT LIKE 'schedule-ticket:%' """,
                (
                    "done"
                    if status == "approved"
                    else "needs_revision"
                    if rejected or not approve
                    else "awaiting_approval",
                    reason,
                    due_date,
                    id,
                    house,
                ),
            )
            if row["kind"] == "ticket" and not approve:
                db.execute(
                    "UPDATE cases SET status='revision_required' WHERE id=? AND house=?",
                    (p.get("case_id"), house),
                )
            db.execute(
                "INSERT INTO audit(actor,action,entity,created) VALUES(?,?,?,?)",
                (actor, status, id, time.time()),
            )
            outcome = {"id": id, "status": status}
            if row["kind"] == "ticket" and approve:
                outcome["work_id"] = db.execute(
                    "SELECT w.id FROM work_orders w JOIN tickets t ON t.id=w.ticket WHERE t.draft=?", (id,)
                ).fetchone()["id"]
            if row["kind"] == "schedule" and approve:
                outcome["assigned_count"] = len(selected or {})
            return outcome

    def advance(self, id, house, actor, status, note=""):
        with self.store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM work_orders WHERE id=? AND house=?", (id, house)).fetchone()
            if not row:
                raise KeyError(id)
            if row["status"] == status:
                return dict(row)
            if (row["status"], status) not in {("scheduled", "in_progress"), ("in_progress", "completed")}:
                raise ValueError("Сначала согласуйте и назначьте работу; завершить можно начатую работу")
            if status == "completed" and len(note.strip()) < 5:
                raise ValueError("Укажите результат и основание завершения работ")
            if status == "in_progress":
                job = self.store.record(house, row["job_id"])
                for dep in (job or {}).get("depends_on", []):
                    previous = db.execute(
                        "SELECT status FROM work_orders WHERE house=? AND job_id=?", (house, dep)
                    ).fetchone()
                    if not previous or previous["status"] != "completed":
                        raise ValueError("Сначала завершите предшествующую работу: " + dep)
            db.execute("UPDATE work_orders SET status=?,completion_note=? WHERE id=?", (status, note, id))
            db.execute("UPDATE cases SET status=? WHERE id=? AND house=?", (status, row["case_id"], house))
            c = db.execute("SELECT * FROM cases WHERE id=?", (row["case_id"],)).fetchone()
            if c:
                self.notify(
                    db,
                    house,
                    c["resident"],
                    "Работы завершены" if status == "completed" else "Бригада приступила к работе",
                    row["title"] + (". " + note if note else ""),
                    status + ":" + id,
                )
            db.execute(
                "INSERT INTO audit(actor,action,entity,created) VALUES(?,?,?,?)",
                (actor, status, id, time.time()),
            )
            return {"id": id, "status": status}

    def specify_work(self, id, house, spec):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM work_orders WHERE id=? AND house=?", (id, house)).fetchone()
            if not row:
                raise KeyError(id)
            if row["status"] not in {"needs_details", "approved"}:
                raise ValueError("Назначенную работу нельзя менять без пересогласования графика")
            if spec["skill"] not in {c["skill"] for c in self.crews(house)}:
                raise ValueError("Нет бригады нужной квалификации")
            if spec["zone_id"] not in {"all"} | {z["id"] for z in self.store.records(house, "zone")}:
                raise ValueError("Подъезд не найден")
            if not 1 <= spec["duration"] <= 8:
                raise ValueError("Продолжительность — от 1 до 8 часов")
            db.execute(
                "UPDATE work_orders SET skill=?,duration=?,zone_id=?,status='approved' WHERE id=?",
                (spec["skill"], spec["duration"], spec["zone_id"], id),
            )
            return {
                "id": id,
                "job_id": row["job_id"],
                "status": "approved",
                "next_step": "Подберите время с агентом, затем утвердите черновик графика. Параметры работы не являются назначением.",
            }

    def prepare_case(self, id, house, actor):
        case = self.store.one("SELECT * FROM cases WHERE id=? AND house=?", (id, house))
        if not case:
            raise KeyError(id)
        if self.store.one("SELECT id FROM work_orders WHERE case_id=?", (id,)):
            raise ValueError("По обращению уже создана работа")
        if case["status"] == "out_of_scope":
            raise ValueError("Обращение вне тематики дома")
        draft = self.store.draft(
            house,
            actor,
            case["run"],
            "ticket",
            {
                "title": "Проверить обращение: " + case["text"][:100],
                "body": "По сообщению жильца; факт требует проверки.\n\n" + case["text"],
                "case_id": id,
                "zone_id": case["zone_id"],
                "sources": [],
                "evidence_status": "unverified_report",
                "request_evidence": {"run": case["run"], "owner": case["resident"], "text": case["text"]},
            },
        )
        if draft["status"] == "rejected":
            return self.reopen(draft["id"], house)
        return {"id": draft["id"], "status": draft["status"]}

    def retry_case(self, id, house):
        case = self.store.one("SELECT * FROM cases WHERE id=? AND house=?", (id, house))
        if not case:
            raise ValueError("Обращение не найдено")
        run = self.store.one("SELECT * FROM runs WHERE id=?", (case["run"],))
        if run["status"] in {"queued", "running"}:
            return {"id": run["id"], "status": run["status"]}
        if self.store.one("SELECT id FROM work_orders WHERE case_id=?", (id,)) or self.store.one(
            "SELECT id FROM drafts WHERE run=? AND status IN ('pending','partial','approved')", (run["id"],)
        ):
            raise ValueError("По обращению уже есть заявка; сначала рассмотрите её")
        if run["status"] == "refused":
            raise ValueError("Измените текст вопроса вне тематики и отправьте новое обращение")
        new_run = self.store.enqueue(
            case["resident"], run["session"], case["text"], "retry:" + run["id"], "notice"
        )
        with self.store.connection() as db:
            db.execute("INSERT OR IGNORE INTO case_runs VALUES(?,?)", (id, new_run))
            db.execute(
                "UPDATE cases SET run=?,status='checking' WHERE id=? AND house=? AND run=?",
                (new_run, id, house, run["id"]),
            )
        return {"id": new_run, "status": "queued"}
