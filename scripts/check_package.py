"""Validate the specification package, not the unimplemented application."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from decimal import Decimal, localcontext, ROUND_HALF_UP
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def local_path(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root.resolve()):
        raise ValueError("Path escapes the project: " + relative)
    return candidate


def graph_errors(plan: dict, state: dict, root: Path) -> list[str]:
    errors: list[str] = []
    tasks = plan.get("tasks", [])
    ids = [task["id"] for task in tasks]
    if len(ids) != len(set(ids)):
        errors.append("Duplicate task IDs")
    by_id = {task["id"]: task for task in tasks}
    phase_ids = {phase["id"] for phase in plan.get("phases", [])}
    if set(state.get("tasks", {})) != set(ids):
        errors.append("Plan/state task IDs differ")
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(task_id: str):
        if task_id in visiting:
            errors.append("Task dependency cycle involving " + task_id)
            return
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency in by_id[task_id].get("depends_on", []):
            if dependency not in by_id:
                errors.append(task_id + " has unknown dependency " + dependency)
            else:
                visit(dependency)
        visiting.remove(task_id)
        visited.add(task_id)

    for task in tasks:
        visit(task["id"])
        if task.get("phase") not in phase_ids:
            errors.append(task["id"] + " has an unknown phase")
        for key in ("read", "deliverables", "acceptance", "verification"):
            if not task.get(key):
                errors.append(task["id"] + " lacks " + key)
        for relative in task.get("read", []):
            try:
                if not local_path(root, relative).is_file():
                    errors.append(task["id"] + " references missing file " + relative)
            except ValueError as exc:
                errors.append(str(exc))
        status = state.get("tasks", {}).get(task["id"], {})
        if status.get("status") not in {"pending", "in_progress", "blocked", "done"}:
            errors.append(task["id"] + " has invalid status")
        if status.get("status") == "blocked" and not status.get("blocker"):
            errors.append(task["id"] + " is blocked without an explanation")
        if status.get("status") == "done":
            if not status.get("evidence"):
                errors.append(task["id"] + " is done without evidence references")
            for relative in status.get("evidence", []):
                try:
                    if not local_path(root, relative).is_file():
                        errors.append(task["id"] + " evidence file is missing")
                except ValueError as exc:
                    errors.append(str(exc))
            for dependency in task.get("depends_on", []):
                if state.get("tasks", {}).get(dependency, {}).get("status") != "done":
                    errors.append(task["id"] + " is done before " + dependency)
    if state.get("release_status") == "complete":
        if any(x.get("status") != "done" for x in state.get("tasks", {}).values()):
            errors.append("Release cannot be complete with unfinished tasks")
        if not state.get("application_implemented"):
            errors.append("Release cannot be complete before application implementation")
    return errors


def ready_tasks(plan: dict, state: dict) -> list[dict]:
    statuses = state.get("tasks", {})
    return [task for task in plan["tasks"]
            if statuses.get(task["id"], {}).get("status") in {"pending", "in_progress"}
            and all(statuses.get(dependency, {}).get("status") == "done"
                    for dependency in task.get("depends_on", []))]


def fixture_errors(root: Path) -> list[str]:
    errors: list[str] = []
    source_manifest = read_json(root / "fixtures/sources.json")
    sources = {source["id"]: source for source in source_manifest["sources"]}
    for source in source_manifest["sources"] + source_manifest["binary_fixtures"]:
        path = local_path(root, source["path"])
        if not path.is_file():
            errors.append("Missing fixture " + source["path"])
            continue
        if hashlib.sha256(path.read_bytes()).hexdigest() != source["sha256"]:
            errors.append("Changed fixture hash " + source["path"])
        if path.stat().st_size > 3 * 1024 * 1024:
            errors.append("Fixture exceeds the MVP file limit " + source["path"])

    reference = read_json(root / "fixtures/reference-case.json")
    proposals = {}
    for quotation in reference["quotes"]:
        proposal = read_json(local_path(root, quotation["proposal_path"]))
        proposals[quotation["id"]] = proposal
        evidence = {item["id"]: item for item in proposal["evidence"]}
        if len(evidence) != len(proposal["evidence"]):
            errors.append("Duplicate evidence IDs")
        fields = [fact["field"] for fact in proposal["facts"]]
        if len(set(fields)) != len(fields):
            errors.append("Duplicate fact fields")
        for fact in proposal["facts"]:
            if fact["status"] in {"UNKNOWN", "CONFLICT"} and fact["value"] is not None:
                errors.append("Unknown/conflicting fact has a fabricated value")
            if fact["status"] == "KNOWN" and (fact["value"] is None or not fact["evidence_refs"]):
                errors.append("Known fixture fact lacks value/evidence")
            if any(eid not in evidence for eid in fact["evidence_refs"]):
                errors.append("Fact references nonexistent evidence")
        for item in evidence.values():
            source = sources.get(item["source_id"])
            if source is None:
                errors.append("Evidence source does not exist")
                continue
            if source["sha256"] != item["source_hash"] or source["revision"] != item["source_revision"]:
                errors.append("Evidence source revision/hash mismatch")
            if item["kind"] == "TEXT_RANGE":
                content = local_path(root, source["path"]).read_text(encoding="utf-8")
                if item["text_artifact_hash"] != source["sha256"]:
                    errors.append("Manual text evidence artifact hash mismatch")
                if not 0 <= item["start"] < item["end"] <= len(content):
                    errors.append("Evidence offsets out of range")
                elif content[item["start"]:item["end"]] != item["excerpt"]:
                    errors.append("Evidence excerpt does not match source span")

    def facts(quote_id):
        return {fact["field"]: fact for fact in proposals[quote_id]["facts"]}

    # This is a fixture oracle, not the application rule engine.
    rules = read_json(local_path(root, reference["rules_path"]))
    mandatory = [rule for rule in rules["rules"] if rule["mandatory"]]
    if len(mandatory) != 1 or mandatory[0].get("operator") != "rated_capacity_at_least" or mandatory[0].get("value") != "1200":
        errors.append("Reference mandatory rule changed")
    results = {}
    for quote_id in ("quote-a", "quote-b", "quote-c"):
        capacity = facts(quote_id)["capacity"]["value"]
        if capacity["unit"] != "kW" or capacity["rating"] != "COP":
            results[quote_id] = "UNKNOWN"
        else:
            results[quote_id] = "PASS" if Decimal(capacity["amount"]) >= Decimal("1200") else "FAIL"
    if results != reference["expected"]["rule_results"]:
        errors.append("Reference capacity result mismatch")
    fx = read_json(local_path(root, reference["fx_path"]))
    if (fx["base_currency"], fx["quote_currency"], fx["rate"], fx["mode"], fx["effective_date"]) != ("EUR", "USD", "1.10", "PROVIDED", None):
        errors.append("Reference FX direction/value/date changed")
    with localcontext() as context:
        context.prec = 64
        c_value = Decimal(facts("quote-c")["price"]["value"]["amount"]) * Decimal(fx["rate"])
        c_value = c_value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if str(c_value) != reference["expected"]["normalized_prices"]["quote-c"] or c_value != Decimal("187000.00"):
            errors.append("Reference conversion mismatch")
        a_value = Decimal(facts("quote-a")["price"]["value"]["amount"])
        if str(c_value - a_value) != reference["expected"]["price_difference_c_minus_a"]:
            errors.append("Reference price difference mismatch")
    if reference["expected"]["final_award"] is not None:
        errors.append("Reference must not claim a final award")
    if (root / "fixtures/files/offer-a.pdf").read_bytes() != (root / "fixtures/files/offer-a-copy.pdf").read_bytes():
        errors.append("Exact duplicate file fixture changed")
    shared = read_json(root / "fixtures/adversarial/shared-document.json")
    shared_bytes = local_path(root, shared["document_path"]).read_bytes()
    if hashlib.sha256(shared_bytes).hexdigest() != shared["sha256"]:
        errors.append("Shared datasheet hash mismatch")
    if shared["expected"]["automatically_excluded_quotes"]:
        errors.append("Shared document must not automatically exclude quotations")
    return errors


def check(root: Path = ROOT) -> dict:
    errors: list[str] = []
    plan = read_json(root / ".ai/plan.json")
    state = read_json(root / ".ai/state/project-state.json")
    errors.extend(graph_errors(plan, state, root))
    errors.extend(fixture_errors(root))
    controls = read_json(root / "specs/security-controls.json")["controls"]
    task_ids = {task["id"] for task in plan["tasks"]}
    for control in controls:
        if not set(control["tasks"]).issubset(task_ids):
            errors.append(control["id"] + " refers to an unknown task")
    links = 0
    diagrams = 0
    for path in root.rglob("*.md"):
        content = path.read_text(encoding="utf-8")
        if len(re.findall(r"^```", content, re.M)) % 2:
            errors.append("Unclosed code fence: " + str(path.relative_to(root)))
        diagrams += content.count("```mermaid")
        for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", content):
            if re.match(r"(?:https?://|mailto:|#)", target):
                continue
            target = target.split("#", 1)[0]
            if not target:
                continue
            links += 1
            linked = (path.parent / target).resolve()
            if not linked.is_relative_to(root.resolve()) or not linked.exists():
                errors.append("Broken local link in " + str(path.relative_to(root)) + ": " + target)
    for path in root.rglob("*"):
        if path.name in {".github", ".gitmodules"} or (path.name == ".git" and path.parent != root):
            errors.append("Unwanted version-control metadata: " + str(path.relative_to(root)))
    return {"ok": not errors, "errors": errors,
            "tasks": len(plan["tasks"]), "phases": len(plan["phases"]),
            "controls": len(controls), "local_links": links,
            "mermaid_diagrams": diagrams,
            "next_task": next((task["id"] for task in ready_tasks(plan, state)), None),
            "application_verification": "NOT_PERFORMED_BY_THIS_SCRIPT"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        result = check(args.root.resolve())
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result = {"ok": False, "errors": [str(exc)]}
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
