# Autonomous execution protocol

## State authority

`.ai/plan.json` defines tasks, dependencies, deliverables and acceptance criteria. `.ai/state/project-state.json` records actual progress. Neither a generated file nor a passing documentation check makes an application task complete. The handoff is a concise summary, not an independent task-status source.

Task states are `pending`, `in_progress`, `blocked`, and `done`. The release is `not_started`, `in_progress`, `blocked`, or `complete`. A blocked task records its reason, the exact missing input and which verification remains. A completed task has an evidence path, real verification outcomes and completed dependencies.

## Task loop

1. Run `python scripts/check_package.py`; resolve inconsistent plans or broken links without changing the product scope.
2. Run `python scripts/next_task.py`. Read the chosen task and only its referenced specifications.
3. Mark the task in progress and record a bounded plan. Inspect existing implementation before writing.
4. Make a coherent reversible change. Preserve owner data. Keep provider/network configuration outside domain code.
5. Run the task's relevant verification. Fix genuine failures; do not turn verification into a bypass.
6. Record commands, exit codes, observations, test artifacts and unresolved risks using [the evidence template](templates/task-evidence.md).
7. Mark done only after all task acceptance criteria are met. Update [state](state/project-state.json) and [handoff](state/handoff.md). Continue to the next ready task.

Use another reviewer when available for authentication, file isolation, job fencing and financial calculations. Record self-review honestly when no separate reviewer is available. Review is a development activity, not a mandatory user approval gate.

## External blockers

Create the real provider adapter and test it against deterministic test doubles before credentials arrive. Keep genuine live checks pending and clearly visible. T09 may complete with the adapter and transport tests; T19 requires actual text and vision execution. This distinction allows progress without misrepresenting functionality.

If the hosted environment is unavailable, finish local operation and document the hosted prerequisites. Do not invent a public URL, successful deployment, scanner status or live exchange-rate response. T20 may proceed after T18 while T19 is credential-blocked; it has independent `local_delivery` and `hosted_deployment` evidence; its required completion criterion is the working local delivery plus an executable hosted deployment guide. A hosted URL remains `not_deployed` until actually verified. Completing T20 never substitutes for T19: the full MVP release is complete only when all 20 tasks, including genuine text/vision validation, are done.

## Recovery from interruption

Read the handoff and state, inspect the filesystem and database migration status, and re-run only checks needed to verify the unfinished task. Do not start again from P01 or blindly recreate data. If a command's outcome is unknown, inspect its resulting state before rerunning it. Apply the same discipline to external requests and database migrations.

## Verification discipline

Test IDs in [acceptance](../specs/acceptance.md) describe application scenarios. Bootstrap tests under `tests/bootstrap/` validate this specification package only. Keep separate evidence for mocked adapters, real providers, the local integrated application and a hosted deployment. No evidence category substitutes for another.

The package manifest records the original delivered snapshot. Expected implementation edits will change it; do not restore old files merely to satisfy original hashes. Use `scripts/check_package.py` for ongoing structure checks, and regenerate a delivery manifest only when packaging a new reviewed release.
