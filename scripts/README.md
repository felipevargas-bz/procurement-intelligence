# Package utilities

These utilities operate on specifications and synthetic fixtures. They are not the application, a deployment system or proof that application controls work.

- `python scripts/check_package.py` checks the task graph, progress consistency, source hashes, evidence spans, reference arithmetic, local Markdown links and unwanted repository metadata.
- `python scripts/next_task.py` prints the next ready task and recorded blockers without mutating state.
- `python scripts/validate_contracts.py` validates selected JSON Schema definitions and examples; install the optional dependency listed in `contracts/requirements-validation.txt` first.
- `python -m unittest discover -s tests/bootstrap -v` exercises regressions in these utilities, including false completion claims, evidence mutation and changed fixture assumptions.

An evidence file's existence is not proof that its contents are true. The agent and owner must inspect the actual recorded outcomes. The package checker does not execute runtime acceptance scenarios, contact model providers, scan uploads or authenticate a user.

Local operator tools:

- `python3 scripts/create_local_secrets.py` creates random mounted secrets without replacing existing values.
- `python3 scripts/backup.py` creates, verifies and restores encrypted local snapshots. See [the command examples](../infra/README.md).
