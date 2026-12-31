# CheckIt Server

[中文部署指南](README_CN.md) · [Operations](OPERATIONS.md) · [Configuration template](.env.example)

Run a bilingual research data review workspace on a single institutional host. Members can upload a manuscript and supporting data, verify the model destination, and download a Markdown checklist linking proposed revisions to evidence. Follow-up questions can reopen the original files.

**Where data goes** · The host keeps the files and reports. Each authorized review sends a question, filenames, extracted content and calculated evidence to the configured inference endpoint. Vision can also send image previews. For on-site processing, choose an approved internal endpoint and verify gateway routing, retention and logging.

## Try it with a simulated gateway

Use a local Docker engine with Compose 2.24+ and Python 3.11–3.13. The first build downloads the base image and Python packages. The test uses a local mock and needs no model credentials.

```sh
docker compose build checkit
python tests/smoke_compose.py
```

The test submits a synthetic CSV through Responses, switches to Chat Completions and checks the previous report survived the container change. It verifies a second submission, deletes both threads and removes the temporary stack and volume. This tests the integration and the numerical evidence supplied to the model. Evaluating model quality requires a separate review.

## Connect your model

1. Copy `.env.example` to `.env`. Restrict file access to the operator.
2. Enter your own approved gateway, model ID and dedicated key or [mounted secret](OPERATIONS.md#secret-file). The following domain and model are examples. CheckIt rejects placeholders and incomplete configurations.

```dotenv
CHECKIT_BASE_URL=https://gateway.example.org/v1
CHECKIT_MODEL=your-model-id
CHECKIT_API_STYLE=responses
CHECKIT_AUTH=bearer
CHECKIT_API_KEY=
CHECKIT_STREAM=true
CHECKIT_ORIGIN=http://127.0.0.1:8080
CHECKIT_VISION=false
```

The server ignores generic `OPENAI_*` settings, including credentials used by other tools. For an intentionally unauthenticated gateway only, set `CHECKIT_AUTH=none` and leave both key fields empty.

| Gateway interface | CHECKIT_API_STYLE | Path CheckIt appends |
| --- | --- | --- |
| [Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) | `responses` | `/responses` |
| [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) | `chat_completions` | `/chat/completions` |

Keep the API prefix such as `/v1` in the base URL. Omit the last column from the URL. Inside Docker, loopback points to the container itself. Choose a reachable gateway hostname.

3. Start the service and create a personal access code.

```sh
docker compose up -d --build
docker compose ps
docker compose exec checkit python -m checkit_server.admin issue member01
```

Give the printed code only to that member. Codes are reusable. Each code owns a separate history. Browser sessions expire after 12 hours. To invalidate a code and its sessions, run `docker compose exec checkit python -m checkit_server.admin revoke member01`. Use a new label for replacement access. Previous history stays with the old identity.

4. Optionally run `docker compose exec checkit python -m checkit_server.admin probe`. It sends one short synthetic text request and **may incur charges**. Startup does not probe the model. Pending authorized jobs can resume and incur charges after a restart.
5. Open [http://127.0.0.1:8080](http://127.0.0.1:8080). Switch to English or set `CHECKIT_LANGUAGE=en` before startup. Sign in, select **Try sample data**, check the destination and confirm. This invokes your configured model.

The sample gives group A a mean of **8.4 per reading** or **6.0 per electrode**. Group B stays at **7.0**. The ranking reverses. Means alone cannot establish statistical significance.

## Long answers and timeouts

[Streaming](https://developers.openai.com/api/docs/guides/streaming-responses) is enabled by default. The server receives incremental output and the browser shows the character count. Only complete answers become saved reports. Interruptions, refusals, generation limits and timeouts never trigger automatic resubmission.

By default the service allows 180 seconds of network inactivity and a total of 900 seconds per streaming call. Upstream buffering or a shorter gateway deadline can still interrupt generation. If your gateway rejects streaming, set `CHECKIT_STREAM=false` and recreate the container. If it simply returns a complete JSON reply, CheckIt uses that same response.

## Before inviting members

- Set up an [HTTPS reverse proxy](OPERATIONS.md#https) and restrict access to your intended network. Compose binds to loopback by default.
- Each member can submit 30 requests per UTC day by default. Accepted follow-ups and failures count. The queue allows 32 outstanding requests overall and two per member. Two workers run concurrently. Configure a spending limit at your gateway.
- Queued work survives browser and server restarts. Interrupted calls are marked failed to avoid duplicate billing. Model and disclosure changes invalidate pending submissions.
- Each follow-up sends the question and previous exchange, with up to 16,000 characters of the previous answer. **Recheck all original files** adds a fresh extraction. Each branch allows ten follow-ups.
- A thread expires 24 hours after first submission by default. Users can delete it early once its jobs finish. Deletion cannot recall downloads, backups or data already sent to a model.

## Input coverage

| Material | Scope |
| --- | --- |
| TXT, Markdown, CSV, TSV | UTF-8 or BOM-marked UTF-16, 4 MiB each. CSV/TSV receive a duplicate row screen and a weighting comparison for recognized three-column tables |
| Python `.py` | Direct upload or inside a ZIP, same encoding and 4 MiB per-file limit. CheckIt reads source as text with line numbers and indentation. It never imports or runs it. Remove secrets, personal data and internal addresses before authorizing transmission of code and comments |
| XLSX | Multiple sheets including hidden sheets and rows. Reads values and formula caches without recalculation or chart rendering |
| DOCX | Body text, tables, and referenced JPEG/PNG images when vision is enabled. Excludes headers, comments, footnotes and deleted revisions |
| PDF | Text layer only. Supply OCR for scans and upload important figures separately |
| JPEG, PNG | Requires `CHECKIT_VISION=true` and a compatible gateway. Up to four previews, longest side 1,600 pixels |
| ZIP | Up to 32 source files. ZIP and Office containers share 1,500 entries and 64 MiB expanded. Nested generic archives, macros and encrypted packages are rejected |

Each submission accepts up to 20 uploads totaling 20 MiB. Default text budget is 60,000 characters. Check the coverage warnings and verify findings against originals. Export legacy Office and Origin projects first.

This edition combines selected CheckIt guidance and local checks with one model request per turn. It runs independently of other CheckIt sites.

[MIT + NO CLAUDE license](LICENSE) · [Provenance](THIRD_PARTY.md)
