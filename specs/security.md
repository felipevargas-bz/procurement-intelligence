# Security implementation contract

Status: **DESIGNED**. Every requirement below needs implementation evidence. This contract defines a single-user application, not a general identity platform.

## SEC-A: Account and password

- Enforce at most one owner in the database with a singleton constraint; startup remains unready for normal use until bootstrap is complete. No signup, invitation, user-management API or default password.
- Normalize the username consistently and restrict it to 3–64 ASCII letters, digits, periods, underscores or hyphens. Treat password text consistently using NFC normalization at creation and verification; preserve spaces and case. Accept 15–128 Unicode characters after normalization, reject overlong input, and use a local common-password blocklist. Never truncate.
- Use a maintained Argon2id implementation, fresh library-generated salt and encoded parameters. Starting parameters: memory 65,536 KiB, iterations 3, parallelism 1. Benchmark the target machine; minimum 19,456 KiB, 2, 1. Rehash on successful login when the configured cost increases.
- The local create/reset CLI uses a hidden prompt and confirmation. Reset atomically updates the hash, revokes all sessions and writes an audit event. Only trusted local operator access can invoke it. Do not place password values in arguments, logs or examples.
- Reject invalid credentials with the same 401 message. Perform a dummy password verification for unknown usernames. Bound the login request to 8 KiB and concurrent password-hash work to two verifications.

## SEC-B: Browser session protocol

The browser API prefix is `/api`; the proxy maps it to backend `/v1`.

| Operation | Behavior |
|---|---|
| `GET /v1/auth/session` | Return authenticated state and a CSRF token. Reuse a valid session. Without one, create/reuse a preauth record lasting ten minutes and set its cookie. |
| `POST /v1/auth/login` | Accept JSON `{username,password}` with preauth cookie, `X-CSRF-Token` and exact application Origin. Consume preauth on success, revoke prior authenticated sessions and create a new authenticated session. |
| `POST /v1/auth/logout` | Validate session, Origin and CSRF; revoke session and expire the cookie; return 204. |
| `POST /v1/auth/activity` | Validate session, Origin and CSRF; update meaningful activity without extending absolute expiry; return 204. |

A successful authenticated response contains `authenticated:true`, `owner:{id,username}`, `csrf_token` and `expires_at`. An unauthenticated session response contains `authenticated:false` and `csrf_token`. Never include the bearer token in JSON. Use `Cache-Control: no-store` on every authentication and private API response.

Generate each bearer token from 32 cryptographically random bytes and store only its SHA-256 digest. This fast digest is acceptable for a high-entropy random token and must not replace Argon2id for passwords. Generate an independent 32-byte CSRF token stored in the bound preauth/session row, compare it in constant time and return it only through the same-origin, noncached session response. The frontend retains CSRF in memory. Do not log either value or place it in a URL.

Authenticated sessions expire after 30 minutes of meaningful inactivity and at an absolute maximum of eight hours. Background polling and passive status reads never extend inactivity. The frontend sends `POST /v1/auth/activity` through the proxy no more than once per minute and only after real keyboard or pointer interaction; explicit user mutations also update activity. A timer alone is not activity. Expiry is checked server-side on every request. Login and reset rotate credentials; logout is server-side revocation.

HTTPS cookie names are `__Host-pi_session` and `__Host-pi_preauth`: `Secure; HttpOnly; SameSite=Lax; Path=/`, with no `Domain`. The explicitly loopback-only local profile uses `pi_session_dev` and `pi_preauth_dev`, the same attributes except `Secure`, and no public ingress. Startup rejects a development profile with a non-loopback application origin. Clear obsolete/preauth cookies after login and session cookies after logout. Do not store bearer credentials in browser storage.

Login validation order is bounded input, trusted proxy, Origin, preauth/CSRF, throttle, password verification, transactional session replacement. No mutation works through GET. Every mutation requires the exact configured browser Origin and a valid bound CSRF token; return 403 for a mismatch. JSON is required except the explicitly bounded multipart upload endpoint. No wildcard credentialed CORS is configured.

## SEC-C: Brute-force and resource limits

Persist throttle counters in PostgreSQL so API restarts do not reset them. Starting limits: five failed logins per normalized candidate username per 15-minute window, 20 failed logins globally per 15-minute window, and 60 preauth creations per 15-minute window per verified client source. Return generic 429 with bounded `Retry-After`; no permanent account lock. Bound counter cardinality and expire old buckets. Reserve attempts atomically before expensive verification to prevent concurrency bypass. Untrusted `X-Forwarded-For` cannot choose a counter key; retain global protection when the deployment cannot establish trustworthy client identity. Document the resulting temporary availability tradeoff for one account.

Limit active processing jobs and uploads per session, queue size and disk use. Default processing concurrency is one. User-supplied page counts, model token estimates and MIME headers never bypass server-enforced bounds.

## SEC-D: Web proxy and API boundary

The server proxy targets only an operator-configured origin and explicitly permitted backend routes/methods. Reject path traversal, encoded separators, absolute URLs, unexpected methods and redirects. Forward only required cookies, content type, Origin, CSRF, idempotency/revision headers and bounded request metadata. Strip client proxy credentials and forwarding headers. Inject `X-Backend-Proxy-Key` from server-only configuration; the API verifies it even for login. It supplements the user's session rather than authenticating the owner.

Do not forward upstream cookies with a Domain attribute. Preserve approved host-only cookies using separate `Set-Cookie` headers. Reject unexpected cookie names/attributes. Set the public web Host allowlist and compare the actual browser Origin against configured `APP_ORIGIN`; do not substitute the backend origin or trust a browser-supplied forwarded host.

Enforce one file, 3 MiB/file and 4 MiB total multipart request at proxy and backend. Use bounded reads rather than unbounded `request.formData()` buffering. Bound JSON/page-preview/report responses below the deployed response limit, with pagination where necessary. Never proxy arbitrary original-file downloads or external image URLs.

All business endpoints require an authenticated session and enforce case relationships. Parameterize SQL, validate typed payloads and reject unknown writable properties. Use optimistic revision checks for human edits; never allow model input to select ownership or confirmation state.

## SEC-E: Files, parser and AI

- Allow PDF, UTF-8 TXT, PNG and JPEG only. Check extension, declared type and actual content; reject archives, office files, executable content, path traversal and malformed unsupported inputs. Generated storage names replace supplied filenames.
- Stream uploads to private quarantine; compute digest and byte count; commit metadata and jobs only after durable storage. Reconcile orphan temporary files safely. A committed source cannot reference a missing partial file.
- Scan uploaded bytes before any document parser or provider receives them. Require successful ClamAV response and signatures no older than 24 hours. Health failure, timeout, limit exceeded or incomplete inspection is blocked, never clean. Manual form/email text records binary scanning as `NOT_APPLICABLE`.
- Parser: no network, secrets, database credentials or Docker socket; non-root, read-only root filesystem, dropped capabilities, no-new-privileges, bounded temporary storage, memory/CPU/PID limits and default seccomp. Publish only one active job in a read-only parser input spool; keep pending jobs and originals worker-private, and give the parser a separate bounded writable output spool. The parser never mounts protected artifact storage. Import outputs by bounded-copying regular files through no-symlink descriptors into worker-private temporary files, validating hashes over those copies and atomically publishing them; never move parser-owned inodes into trusted storage. Clear the shared slot only after import and confirmed completion or termination. Validate UUID paths and never invoke a shell with document-derived text.
- Bound processing to 20 PDF pages, 25 megapixels/image and 60 seconds per parser job. Set a decoded-output/spool limit before rendering, not only an encoded upload limit. Validate parser result sizes/schema and page associations before importing.
- AI endpoints and model identifiers are operator configuration. Use HTTPS, connection/read timeouts and response-size limits; disallow redirects and document-supplied URLs. No arbitrary browsing, code execution, tools or database commands. Treat text and image content as untrusted evidence. Validate response schema, provenance and field types; human confirmation is mandatory. Log usage metadata, never raw prompts or evidence.
- Render source and model text as escaped text. Sanitized Markdown must disable raw HTML and unsafe links. Serve only controlled raster previews with fixed content type. Apply CSP, `nosniff`, frame restrictions, a restrictive referrer policy and HTTPS transport headers in the hosted profile. No HTML injection convenience APIs.

## SEC-F: Runtime, audit and verification

Keep PostgreSQL and scanner ports private. Runtime database roles cannot create schema or act as superuser; migrations use separate credentials. No application container mounts a Docker socket. Use narrowly scoped volumes and immutable tested images; apply Docker isolation according to the [engine security documentation](https://docs.docker.com/engine/security/).

Audit meaningful mutations in the same transaction as the changed record. Protect audit rows from ordinary updates/deletes. Audit history is not described as tamper-proof: the local operator still controls the host and database. Emit redacted structured logs with request/run identifiers, bounded errors and no stack traces in user responses. Dependency and image vulnerability checks must inspect the versions actually delivered; unsupported or exploitable findings need resolution or an explicit documented delivery limitation.

Required negative tests include invalid/revoked/expired sessions, session fixation, wrong Origin/CSRF, throttle persistence, direct proxy bypass, unknown payload fields, foreign-case identifiers, SQL-like text, oversized/truncated files, scanner outage, parser timeout, malicious document instructions, unsafe model output, secret-free logs and restored-session invalidation. The full product test set is in [acceptance criteria](acceptance.md). Record actual outcomes; never mark these controls verified from this document alone.
