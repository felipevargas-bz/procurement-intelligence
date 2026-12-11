# Operations and deployment

## Delivery status and operating contract

The local application runs with Docker Compose. See [first startup](../../START_HERE.md) and [local commands and backup procedures](../../infra/README.md). The [verification guide](verification.md) records acceptance coverage and remaining checks. The optional HTTPS profile has a [separate deployment guide](../../infra/hosted.md).

## Configuration

Supply a checked example configuration containing names and safe placeholders only. Validate configuration at startup and fail with a redacted explanation when required values are missing.

| Setting group | Required behavior |
|---|---|
| Deployment | Explicit `local` or `https`; exact application origin and private backend origin |
| Proxy | Random server-only shared credential; constant-time verification at API |
| Database | Separate migration and runtime credentials; persistent volume |
| Session | Fixed cookie policy by profile, idle/absolute expiry and throttle limits |
| AI | Operator-configured provider origin, model identifiers, key, budget and timeout |
| Scanner/parser | Size/page/pixel/time limits; scanner signature freshness threshold |
| Storage | Private generated paths, spool limit, minimum free-space threshold |

Use mounted secret files or a protected local environment file, and server-only Vercel environment variables for the web proxy credential. Never use a public frontend environment-variable prefix for a secret. Keep the AI key only in the worker. Passwords are supplied through the bootstrap/reset command's hidden prompt rather than command-line arguments.

The local profile binds published development ports to `127.0.0.1`; the web server accepts only the configured localhost host. It uses explicitly named development cookies. The HTTPS profile refuses insecure origins and development cookies. Database, worker, scanner and parser ports are never exposed through the tunnel. Application login and the proxy credential remain required in both profiles.

## First installation

1. Validate supported runtime versions, available memory, free disk space and Docker permissions. ClamAV can dominate memory use: consult its [current installation requirements](https://docs.clamav.net/manual/Installing.html) and measure the chosen image rather than assuming a tiny container will work.
2. Create persistent volumes and secrets with restrictive permissions. Start PostgreSQL and run migrations once using the migration credential.
3. Run the local owner bootstrap command. It must reject a second account, leave an existing account untouched and never print a password or hash.
4. Start scanner updates and wait for scanner readiness. Start the parser, API, worker and local web interface.
5. Sign in and exercise manual input, a clean file, OCR, review, comparison and report download. Run the reference case and record its results.
6. Configure a genuine AI provider and perform one text and one vision extraction using synthetic data. Until this succeeds, label live AI verification as pending.

See the [operator commands](../../infra/README.md) for owner creation, password reset, job inspection, health checks and encrypted snapshots. When ClamAV cannot refresh its database and the installed signatures are stale, uploads remain quarantined until signature freshness recovers and the scan is retried.

## Health and normal operation

A private liveness check reports only that the API process responds. Authenticated readiness reports database availability, worker heartbeat, queue age, scanner freshness, parser heartbeat, storage capacity and configured provider capability. A provider key being present is not evidence of a successful provider call. Health responses and logs do not disclose secret values or full provider errors.

Use structured stdout logs and a compact status page. No separate dashboard infrastructure is required. Correlate errors with a request ID and run ID; retain the actionable failure code in the database. Audit data is durable application history, while logs support diagnosis.

## Recovery actions

| Symptom | Safe action |
|---|---|
| Scanner unavailable or outdated | Leave files blocked, restore updates/readiness, retry the scan stage |
| AI timeout or exhausted budget | Preserve original input and completed OCR; show the reason; retry only within the configured policy |
| Worker stopped | Restart it; expired leases become eligible for recovery; reject stale completions |
| Parser exceeded limits | Terminate bounded processing and show the supported limit; do not disable the limit |
| Tunnel or host offline | Show unavailable status; restore connection; refresh persisted state |
| Disk almost full | Stop accepting new uploads before exhaustion; preserve existing data; remove only proven orphan temporary artifacts |
| Forgotten password | Run trusted local reset; revoke all sessions; sign in with a new password |

Automatic retries cannot promise exactly-once billing by a model provider. A timeout can leave the remote outcome uncertain. Preserve the attempt and budget reservation until reconciled; do not disguise a second paid request as the first.

## Backup and restore

For this single-user installation, a short maintenance window is acceptable. Stop new writes, pause the worker, let active operations finish or expire safely, then back up PostgreSQL and the private file volumes as one recorded snapshot. Use a manifest of file digests and schema version. PostgreSQL's [dump documentation](https://www.postgresql.org/docs/current/backup-dump.html) describes logical backup tools; a database dump alone does not include the application's external files.

Encrypt backups, restrict their access and keep a copy outside the original machine or disk. Do not bundle plaintext environment files, provider keys or active sessions into a distributable archive. On restore, keep remote ingress and provider calls disabled; restore into fresh volumes, validate the file manifest, run the matching migration checks, revoke every restored session and inspect pending jobs before resuming the worker. Demonstrate that a case, its evidence and finalized report still match. Never test restore by overwriting the only live copy.

MVP retention is explicit and conservative: keep original case data until an owner-approved deletion feature exists. Temporary parser artifacts may be cleaned after successful durable import using an age and reference check. Do not introduce automatic deletion of reports or sources.

## Hosted profile verification

Use a stable HTTPS backend tunnel and the deployed frontend's exact origin. Configure the web server's fixed upstream and shared credential. Every proxy request must overwrite any client-supplied proxy credential, strip untrusted forwarding headers and enforce the route allowlist. Return multiple `Set-Cookie` headers separately; do not collapse them into one header.

Verify login/logout, rejected CSRF requests, rejected direct tunnel requests, a 3 MiB upload, an oversized request, polling after a browser refresh, a complete AI document flow and safe report download through the actual hosted URL. Inspect the browser bundle for secrets. Verify caching is disabled for authenticated API responses. Check current [Vercel function limits](https://vercel.com/docs/functions/limitations), including response limits, before deployment.

Public availability is recorded only after these checks pass and deployment authority exists. Missing hosting credentials must not block completion of the local application. These checks demonstrate the implemented boundaries; they do not constitute security certification or guaranteed resistance to every attack.
