# Procurement Intelligence

Procurement Intelligence is a self-hosted workspace for comparing supplier quotations. It brings purchase requirements, supplier evidence, exchange rates, and review decisions together so the owner can explain a recommendation and reproduce it later.

The application supports one owner account and an English or Spanish interface.

## What you can do

- Describe a purchase, prepare requirements manually or with a configured AI provider, and confirm the order of comparison priorities.
- Add quotations from pasted text, structured forms, PDF, TXT, PNG, or JPEG. Review extracted facts beside their original evidence and record corrections.
- Evaluate confirmed facts against typed mandatory requirements. Rank eligible offers by the selected priorities, keep unknowns visible, and exclude confirmed duplicates from ranking while retaining their records.
- Compare prices in USD, EUR, or COP. Use applicable supplied or manual rates, or retrieve a supported official reference rate.
- Preview a report, save an immutable version, and download Markdown or JSON. Supplier questions are editable drafts that can be copied.

## Quick start

**Requirements** · Docker Engine or Docker Desktop with Compose v2, Python 3.11 or newer, and a terminal that can accept a hidden password prompt.

From the project root, start the local services.

```bash
python3 scripts/create_local_secrets.py
docker compose up --build -d --wait
```

Create the owner account once and enter a password at the prompts.

```bash
docker compose run --rm migrate python -m app.cli owner create my-username
```

Open [http://localhost:3000](http://localhost:3000) and sign in. The default profile binds the web service to loopback and stores PostgreSQL data and private files in named volumes. Keep the generated secrets private. The [startup guide](START_HERE.md) covers the workspace and the WSL terminal option.

## Use the workspace

1. **Describe the purchase.** Add mandatory requirements, then confirm the ranking priorities. Each additional priority breaks ties on those above it.
2. **Add quotations.** Upload a file, paste one or more offers, or enter the facts you have.
3. **Review details.** Check the facts against the original. Keep unavailable supplier information marked as unknown.
4. **Compare and report.** Check eligibility and the applied rates, review the recommendation and outstanding questions, then save and export a report version.

The [synthetic reference case](fixtures/reference-case.json) illustrates an eligible pair of offers, a quotation requiring technical clarification, and a duplicate. Its supplied EUR/USD rate of 1.10 converts EUR 170,000 to USD 187,000.

## Configuration and operations

The base profile supports manual setup, quotation review, and deterministic evaluation. Enable AI assistance by configuring the worker with a supported provider and a protected credential file. See [local operations](infra/README.md#provider-configuration) for provider setup and usage limits. The same guide covers service checks, password reset, encrypted backup, and isolated restore.

The [optional hosted profile](infra/hosted.md) describes the HTTPS deployment topology. This repository documents the verified local profile.

## Architecture

| Component | Responsibility |
| --- | --- |
| Next.js web app | Bilingual owner workspace and same-origin API proxy |
| FastAPI and PostgreSQL | Owner sessions, requirements, evidence, quotation revisions, audit events, and report snapshots |
| PostgreSQL-backed worker | Durable processing, provider requests, rate retrieval, and deterministic evaluation |
| ClamAV and offline parser | Uploaded-file scanning and isolated document parsing and OCR |

See the [architecture guide](docs/human/architecture.md), [API contract](specs/api.md), and [security specification](specs/security.md).

## Verification and maintenance

```bash
python3 scripts/check_package.py
python3 -m unittest discover -s tests/bootstrap -v
```

These commands validate repository structure, contracts, and synthetic fixtures. The [verification guide](docs/human/verification.md) lists runtime checks, test commands, and verification boundaries. For local support, start with [operations](infra/README.md). Development follows [AGENTS.md](AGENTS.md) and the [implementation phases](.ai/phases.md).

## License

Copyright © 2026 Felipe Vargas. All rights reserved. See [LICENSE](LICENSE) for the project's terms. Third-party notices apply to their respective components.
