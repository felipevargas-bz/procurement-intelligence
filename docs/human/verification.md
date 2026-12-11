# Verification

The repository contains the implemented single-owner application and its supporting contracts, fixtures, and tests. The development phases describe the dependency order for delivery. [Implementation phases](../../.ai/phases.md)

| Area | Local verification |
| --- | --- |
| Foundation | Owner bootstrap, private Compose services, PostgreSQL migrations, session expiry, and CSRF enforcement |
| Cases and jobs | Versioned requirements, structured and pasted intake, durable job recovery, and transactional audit events |
| Documents | File validation, quarantine, antivirus scanning, offline parsing, OCR, and reviewable evidence |
| AI and review | Live purchase preparation and pasted-text extraction, provider budget controls, owner corrections, and reviewed facts |
| Comparison and reports | Deterministic rules, explicit priorities, confirmed duplicates, frozen rates, report finalization, and Markdown and JSON exports |
| Workspace | English and Spanish Chrome journeys, responsive review and priority selection, and saved state after reload |
| Delivery | Local Compose startup, encrypted backup, isolated restore, and a documented optional hosted profile |

Live text preparation and extraction were verified with synthetic inputs. Image-only provider vision through the application remains an outstanding live check. The hosted profile has deployment instructions and has not been verified on a hosted instance.

## Reproduce local checks

From the project root, run the repository checks with Python 3.11 or newer.

```bash
python3 scripts/check_package.py
python3 -m unittest discover -s tests/bootstrap -v
```

For the domain and provider-adapter suites, install the pinned backend dependencies in a Python 3.12 environment.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --require-hashes -r backend/requirements.lock
PYTHONPATH=backend python -m unittest discover -s tests/domain -v
PYTHONPATH=backend python -m unittest discover -s tests/ai -v
```

PostgreSQL integration checks and browser journeys live under [tests](../../tests). Use a separate local instance and synthetic records for runtime tests. Browser scripts read the origin and test owner credentials from standard input. Use the [acceptance scenarios](../../specs/acceptance.md) to select the relevant journey.
