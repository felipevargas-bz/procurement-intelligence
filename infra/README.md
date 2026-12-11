# Local operations

The local Compose project uses a loopback web port, private API, PostgreSQL
and ClamAV, one worker, and a networkless parser with bounded shared spools.
Use the [startup guide](../START_HERE.md) for installation.

Set `SECRET_DIR` in a local Compose environment file if the secret
directory is outside the project. Prepare that directory with permissions
that allow the operator and Docker to read the mounted files. On Windows,
set the directory ACL through the Windows host before storing persistent
credentials. Keep `.env` and `.secrets` private and outside delivery archives.

Use `docker compose ps -a` to see the migration exit status and service health.
Stop and resume with `docker compose stop` and `docker compose up -d`.
PostgreSQL and private storage use named volumes.

## Operator commands

```bash
docker compose run --rm migrate python -m app.cli owner create my-username
docker compose run --rm migrate python -m app.cli owner reset-password
docker compose exec api python -m app.cli health check
docker compose exec api python -m app.cli files reconcile
```

The password prompts are local. Reset atomically revokes prior sessions.
Run `docker compose exec api python -m app.cli jobs inspect RUN_ID` using
the run UUID from the application. The reconciliation command previews aged orphan files.
Invoke it with `--apply` to remove only those unreferenced files. The signed-in
Settings and status view includes queue and service observations.

## Provider configuration

### Google Gemini

Use a Google AI Studio project on the Free tier with no active billing. Confirm
the project status in [Google AI Studio](https://aistudio.google.com/projects)
before enabling the worker. The backend uses the official Gemini Developer
API with `gemini-4-hydrogen`, high reasoning, and the same model for text and
vision. A quota response stops further automated analysis of that source and
leaves the evidence available for manual review.

```bash
export AI_KEY_PATH="$HOME/.config/procurement-intelligence/ai-key"
export GEMINI_FREE_TIER_CONFIRMED=1
docker compose -f compose.yaml -f compose.gemini.yaml build migrate
docker compose -f compose.yaml -f compose.gemini.yaml up -d worker
```

Set `GEMINI_FREE_TIER_CONFIRMED=0` to stage the secret mount while confirmation is pending. The worker continues local processing and leaves Gemini inference disabled. Apply changes with `docker compose up -d --no-deps worker` using the same project and overlay files.

The backend worker loads the mounted file into its process environment as
`GEMINI_API_KEY`. The Gemini request uses the fixed Google API endpoint.
Keep the project on the Free tier while this configuration is enabled. The
API key alone does not identify whether the project has linked billing.
Google's Free tier can use submitted content to improve its products. Use
synthetic data until the owner has reviewed the
[Google terms](https://aistudio.google.com/docs/terms).

With explicit owner authorization to incur charges on the existing Gemini project, set
`GEMINI_ALLOW_BILLABLE=1` and `GEMINI_FREE_TIER_CONFIRMED=0`. Set both
price variables to positive operator-verified values in microdollars per
million tokens. The worker retains its request, token and per-run estimated
cost budgets. Setting these variables does not change Google Cloud billing
or establish which charges the provider applies. Recreate only the worker
with the same Compose project, environment files and Gemini overlay.

### Other compatible providers

The worker uses a fixed HTTPS origin with a compatible
`/v1/chat/completions` endpoint that supports structured JSON and inline JPEG
data for vision. Check your provider's retention configuration before
sending commercial information.

In an operator-owned environment file, set `AI_ORIGIN`, `AI_TEXT_MODEL`,
`AI_VISION_MODEL`, `AI_KEY_PATH`, `AI_INPUT_MICROUSD_PER_MILLION` and
`AI_OUTPUT_MICROUSD_PER_MILLION`. The prices represent millionths of a US
dollar per million tokens. The Docker-readable credential file is mounted
only on the worker. See the optional limits in [the provider override](../compose.ai.yaml).

```bash
docker compose --env-file /protected/provider.env -f compose.yaml -f compose.ai.yaml up -d worker
```

Use synthetic text and a scan to verify actual provider capability before
using real procurement records. Record only redacted metadata. The
[verification guide](../docs/human/verification.md) tracks live validation.

### Switch providers in the local demo

Keep separate credential files in the private operator directory. The
demo uses `openai-key` for OpenAI and `ai-key` for Gemini. Update the
appropriate credential locally and select the matching Compose overlay.
From the project root, apply the OpenAI profile with:

```bash
operator_dir="$HOME/.config/procurement-intelligence"
docker compose --project-name procurement-demo \
  --env-file "$operator_dir/demo.env" --env-file "$operator_dir/demo.openai.env" \
  -f compose.yaml -f "$operator_dir/demo.networks.yaml" -f compose.ai.yaml \
  up -d --no-deps worker
```

To return to Gemini, put a valid Gemini Developer API key in `ai-key`,
review the billing settings in the Gemini profile, and run:

```bash
operator_dir="$HOME/.config/procurement-intelligence"
docker compose --project-name procurement-demo \
  --env-file "$operator_dir/demo.env" --env-file "$operator_dir/demo.gemini.env" \
  -f compose.yaml -f "$operator_dir/demo.networks.yaml" -f compose.gemini.yaml \
  up -d --no-deps worker
```

The worker loads the selected credential when it starts. If the file was
replaced and the profile stayed the same, add `--force-recreate` to the
command. Finish active processing before changing profiles. Saved records,
provider call history, and per-draft attempt limits persist across switches.

## Encrypted backup and isolated restore

Install a supported version of [age](https://github.com/FiloSottile/age/releases).
The verified procedure used age 1.4.0. Create an age identity in a private
directory and save its public recipient separately. Keep the private
identity outside the backup. When WSL uses Docker Desktop interop, export
`PROCUREMENT_DOCKER=docker.exe`.

```bash
age-keygen -o /protected/procurement-backup-identity.txt
BACKUP_RECIPIENT=$(age-keygen -y /protected/procurement-backup-identity.txt)

python3 scripts/backup.py create --project procurement-intelligence \
  --recipient "$BACKUP_RECIPIENT" /protected/procurement.age

python3 scripts/backup.py verify --identity /protected/procurement-backup-identity.txt \
  /protected/procurement.age

python3 scripts/backup.py restore --project procurement-restore \
  --identity /protected/procurement-backup-identity.txt /protected/procurement.age
```

Use the actual source Compose project name. The backup script temporarily
stops web, API and worker writes and resumes the services that were running.
The encrypted archive contains a PostgreSQL dump and private files,
including the hashes and schema revision. Active sessions and configured
service secrets are excluded. Store the archive and identity separately.

Restore into a fresh project with its own protected local secrets. The
command starts only its database and uses temporary storage commands. It
rejects an existing application schema or nonempty destination storage and
verifies the restored file hashes and empty session table. Inspect the
restored database before starting other services. If an interruption leaves
a partial restore, preserve it for diagnosis and use a new project name for
the next attempt.

After verification, start the restored app with an unused loopback port and
a matching `APP_ORIGIN`. Inspect pending jobs before starting the worker or
adding provider configuration. Sign in again using your owner password.

The [hosted profile guide](hosted.md) covers optional Vercel and HTTPS tunnel
setup. No hosted instance is deployed from this workspace.
