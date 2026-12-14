"""Pure OR-Tools CP-SAT solver shared by the ADK tool and rehearsal screen."""

from ortools.sat.python import cp_model


def solve_schedule(jobs: list[dict], crews: list[dict], booked: list[dict], deadline_slot: int) -> dict:
    """Assign one crew and one shift per job while minimizing the last completion slot."""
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
            ends[id] <= min(job["deadline"], deadline_slot) if deadline_slot else ends[id] <= job["deadline"]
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
            intervals[crew["id"]].append(model.new_interval_var(lo, hi - lo, hi, f"busy_{crew['id']}_{i}"))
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
    return {"status": solver.status_name(status), "schedule": plan, "makespan_hours": solver.value(finish)}
