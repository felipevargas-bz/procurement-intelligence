# Optional hosted profile

The local application has been verified. Hosted deployment remains pending.
This configuration requires an owner-authorized Vercel project and a stable
HTTPS tunnel on the owner's machine. The project does not install a tunnel
or publish the site automatically.

## Prepare the local backend

Set `APP_ORIGIN` to the exact HTTPS address assigned to the deployed frontend.
Use the base Compose file with [the hosted override](../compose.hosted.yaml).

```bash
APP_ORIGIN=https://your-approved-frontend.example \
  docker compose -f compose.yaml -f compose.hosted.yaml \
  up --build -d database migrate api worker scanner parser
```

Configure the tunnel to forward to `http://127.0.0.1:8000`, or use the
`API_TUNNEL_PORT` override. Keep the database, scanner and parser outside
the tunnel. Configure the tunnel for the API routes intended for the
frontend. Private API routes enforce the proxy credential and owner session.

## Deploy the frontend with authorization

Configure the Vercel project to build the `frontend/` directory with its npm
lockfile. Set the following server-side environment variables.

| Variable | Value |
| --- | --- |
| `APP_ORIGIN` | Exact public HTTPS origin of the frontend |
| `BACKEND_ORIGIN` | Exact HTTPS origin of the approved stable API tunnel |
| `BACKEND_PROXY_KEY` | Same value as the local mounted backend proxy secret |

The browser calls same-origin `/api/*` routes and receives host-only Secure
cookies. Keep the shared credential in server-side settings. Uploads remain
limited to 3 MiB per file and 4 MiB per request. Verify real body and response
limits on the chosen Vercel configuration. [Vercel function limits](https://vercel.com/docs/functions/limitations)

Before claiming a hosted deployment, verify login/logout, refresh, host and
Origin checks, rejected direct API requests, a 3 MiB file and an oversized
request, queued document recovery, and safe report downloads. Inspect the
static browser bundle and authenticated response caching. Record the actual
URL, settings and results in the handoff after these checks.
