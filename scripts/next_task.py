"""Read the plan and show the next ready task without changing any state."""
import json
from check_package import ROOT, graph_errors, read_json, ready_tasks

plan = read_json(ROOT / ".ai/plan.json")
state = read_json(ROOT / ".ai/state/project-state.json")
errors = graph_errors(plan, state, ROOT)
ready = ready_tasks(plan, state)
blocked = {key: value["blocker"] for key, value in state["tasks"].items()
           if value["status"] == "blocked"}
print(json.dumps({"ok": not errors, "errors": errors,
                  "next_task": ready[0] if ready and not errors else None,
                  "blocked_tasks": blocked,
                  "note": "Selection only. A development agent must implement, verify and record progress."}, indent=2))
raise SystemExit(0 if not errors else 1)
