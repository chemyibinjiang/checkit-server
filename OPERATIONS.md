# Running CheckIt for a team

[Quick start](README.md) · [中文指南](README_CN.md)

## HTTPS

Run one application process on a local disk. Put a trusted proxy on the same host and restrict inbound access to the intended network. For example, set `CHECKIT_ORIGIN=https://review.example.org`, replacing the example with your own dedicated hostname. Keep the root path, original Host and browser Origin. Configure login throttling, timeouts, trusted TLS and an access policy at your perimeter.

An example [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy) with a [request body limit](https://caddyserver.com/docs/caddyfile/directives/request_body) follows. Adapt certificate issuance and access controls to your site before exposing a port.

```caddyfile
review.example.org {
    request_body {
        max_size 21MiB
    }
    reverse_proxy 127.0.0.1:8080
}
```

A 21 MiB request allows 20 MiB of files plus form fields. Forward POST with Content-Length. The browser uses same-origin cookies and `X-CheckIt: 1` for writes. Avoid caches and request-body logging. A host or origin mismatch returns 403. GET `/health` checks worker liveness without model access. It does not test disk capacity or inference reachability.

## Secret file

Keep secrets outside version control. For a [Compose secret](https://docs.docker.com/compose/how-tos/use-secrets/), leave `CHECKIT_API_KEY` blank and create a local `compose.override.yaml` with a path to a restricted, single-line file. Verify that the container user (UID 12000) can read that file. The browser never needs the model key.

```yaml
services:
  checkit:
    secrets: [model_key]
    environment:
      CHECKIT_API_KEY_FILE: /run/secrets/model_key
secrets:
  model_key:
    file: ./secrets/model_key
```

Keep generated codes private as well. Store them in your institution's approved secret manager. Anyone holding a member code can access its history. Use a unique nonidentifying label per code, 1–48 letters, digits, dots, underscores or hyphens. Revoking a code blocks future access and cancels queued jobs. An in-flight request may already have reached the model.

## Settings

Use `.env` for Compose. Set these values in the process environment for a native install. After changing settings, drain active work and run `docker compose up -d --force-recreate checkit`. A restart alone does not reload the env file.

| Variable | Meaning |
| --- | --- |
| `CHECKIT_BASE_URL`, `CHECKIT_MODEL` | Required gateway prefix and model ID. Keep credentials out of URLs. Use an address with a certificate trusted by the client |
| `CHECKIT_API_STYLE` | `responses` sends instructions and input. `chat_completions` sends a system and a user message. Both support streaming and whole JSON replies |
| `CHECKIT_API_KEY`, `CHECKIT_API_KEY_FILE` | Configure exactly one source for Bearer authentication |
| `CHECKIT_AUTH` | Defaults to `bearer`. Explicit `none` requires both key fields to be empty and omits the Authorization header |
| `CHECKIT_STORE` | `false` requests no storage. `omit` leaves out the field for incompatible gateways. Verify the actual retention policy separately |
| `CHECKIT_ALLOW_HTTP` | Defaults to false. Plain HTTP beyond loopback requires explicit opt-in. Reserve it for isolated testing |
| `CHECKIT_VISION` | Defaults to false. Enable only if the endpoint accepts base64 JPEG images in the selected protocol |
| `CHECKIT_STREAM` | Defaults to `true`. Set `false` to omit the stream field on gateways that reject it |
| `CHECKIT_TIMEOUT` | Seconds per network operation while streaming, including the wait for each read. With streaming off this is also the total deadline. Default 180, range 3–900 |
| `CHECKIT_STREAM_TIMEOUT` | Total streaming deadline in seconds. Default 900, range 3–3,600. If extended, increase the Compose shutdown grace period to allow for parsing and generation |
| `CHECKIT_ORIGIN` | Exact HTTPS origin, or HTTP on loopback for development. No path or trailing port added by CheckIt |
| `CHECKIT_PORT` | Host loopback port published by Compose, default 8080. Keep origin and proxy settings consistent |
| `CHECKIT_SITE`, `CHECKIT_LANGUAGE` | Optional team label and default language, `zh` or `en` |
| `CHECKIT_DAILY_LIMIT` | 1–1,000 accepted requests per member per UTC day, default 30 |
| `CHECKIT_WORKERS`, `CHECKIT_CAPACITY` | 1–16 threads, default 2. Capacity includes running and queued work, 1–200, default 32 |
| `CHECKIT_RETENTION_HOURS` | 1–168 hours, default 24. Applies to new threads. Existing expiration times stay fixed |
| `CHECKIT_MAX_CHARS` | Extracted text budget across all materials, 1,000–200,000, default 60,000. Images, previous exchange, instructions and calculations are additional |
| `CHECKIT_BIND`, `CHECKIT_DATA` | Native defaults are 127.0.0.1 and ./data. Compose fixes the container bind address and uses /var/lib/checkit |

For an older installation, replace the `OPENAI_` prefix with `CHECKIT_` in the endpoint, model, protocol and key settings. The application ignores generic `OPENAI_` variables. Configure a dedicated key with its own spending limit. The server counts requests. The gateway handles billing.

The client does not follow redirects, use proxy environment variables, retry failed requests or switch providers. Configure an endpoint that can accept the chosen context and image budget.

## Streaming diagnostics

Allow server-sent events to pass through the model gateway without buffering. The web client polls the local job API. During generation the API reports a transient character count only to the owner. Partial report text and reasoning are never sent to the browser. A gateway that returns JSON instead of events may show no progress. The operator probe checks connectivity, not sustained streaming.

- Chat Completions requires a normal stop and the `[DONE]` sentinel. Responses requires `response.completed` with usable final output. CheckIt discards unfinished replies.
- `upstream_timeout` means the model endpoint returned HTTP 408 or 504. Check the gateway before adjusting local timeouts. `timeout` can indicate a local parsing, network or total time limit. `incomplete` indicates a truncated response or an unsuccessful end to generation.
- The server limits JSON replies and individual event payloads to 4 MiB and streaming responses to 32 MiB including metadata. The final report size guard is 120,000 characters. The client sends no model output token limit.

## Storage and workload

- Use one replica. The SQLite database and process lock live in the named `records` volume. Avoid network filesystems. Keep the same Compose project name across upgrades to reuse that volume. `docker compose down` keeps it. Removing the volume destroys member access and history.
- The server filters expired jobs on read, then removes expired rows at startup and about every 30 seconds. Operators can run `docker compose exec checkit python -m checkit_server.admin purge` to remove expired rows only. Recovering from downtime may delay physical cleanup. Removing rows cannot guarantee erasure of storage blocks, snapshots, proxy files or backups.
- The database contains manuscript text, original files, questions and answers in readable form. Restrict operator access, use encrypted storage, define backup exclusions or compatible retention, and monitor free space. The service does not enforce a total disk quota.
- Default Compose settings provide a read-only application filesystem, temporary memory-backed workspace, 2 GiB RAM and 128 processes/threads. Monitor peak memory and disk, especially before raising concurrency. File extraction has a 35-second wall timeout and additional Linux resource limits. Its subprocess shares the service identity. For untrusted public uploads, provide stronger sandboxing, rate limiting and network isolation first.
- ZIP and Office sizes are checked before extraction. Content coverage is bounded at 10,000 rows/paragraphs, 256 columns per row, 64 sheets and 150 PDF pages per batch. A single image is limited to 16 megapixels and a batch to 48 megapixels. Some coverage warnings are in English in both UI languages.
- A table with headers `group,sample_id,reading` or equivalent supported names gets a comparison of per-reading and equal-per-unit means. Check the design before choosing either. Repeated whole rows alone do not establish an error. Do not rely on the model to adjudicate research integrity.

## Native development

Use Python 3.11–3.13 and uv. The example assumes a private `.env` in the repository root. Check for and remove inherited provider variables in the development shell before using a test environment. Use a local disk and run one process.

```sh
uv sync --frozen
uv run --frozen python -m pytest -q
uv run --frozen --env-file .env python -m checkit_server.admin issue member01
uv run --frozen --env-file .env python -m checkit_server
```

The native server listens on port 8080. To refresh the Docker dependency export after reviewing a lockfile change, run the following command.

```sh
uv export --frozen --no-dev --no-emit-project --no-header --no-annotate --format requirements-txt --output-file requirements.txt
```
