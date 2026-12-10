# Notion Integration API

Save topics and plain-text notes to Notion through a FastAPI endpoint or a command-line script. The API uses one configured Notion destination per deployment.

## Setup

1. Create an internal connection in the Notion Developer portal. Enable **Insert Content** and share the destination database with the connection.
2. Copy the internal integration token and the destination's data source ID. In Notion, open the database **•••** menu, choose **Manage data sources**, and use **Copy data source ID**.
3. Install the pinned dependencies with Python 3.11 or 3.12 and create the local configuration.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

On Windows, run `start.bat` to create the virtual environment and start the development server after configuration.

| Setting | Purpose |
| --- | --- |
| `NOTION_TOKEN` | Internal integration token. Only the server or CLI uses this credential. |
| `NOTION_DATA_SOURCE_ID` | Destination data source UUID. Uses Notion API `2026-12-01`. |
| `DATABASE_ID` | Compatibility option for existing single-source databases. Used when `NOTION_DATA_SOURCE_ID` is empty, with Notion API `2022-06-28`. |
| `NOTION_TITLE_PROPERTY` | Optional title property name or ID. Defaults to `title` for data sources and `Name` for legacy databases. |
| `API_KEY` | Generated HTTP caller credential of at least 32 characters. The direct CLI only needs the Notion settings. |

Export settings in the deployment environment or put them in a local `.env` file. Keep both credentials in secret storage for production. Distribute `API_KEY` only to trusted callers and keep it out of browser-side code. [Notion connection guide](https://developers.notion.com/guides/get-started/create-a-notion-integration) · [Data sources](https://developers.notion.com/reference/data-source)

## Run locally

```bash
python -m uvicorn notion_api:app --reload
```

Open `http://127.0.0.1:8000/docs` for Swagger UI. Use **Authorize** with the HTTP API key. `GET /health` reports that the process has started with valid local configuration. It makes no requests to Notion. `GET /`, `GET /info`, `GET /redoc` and `GET /openapi.json` are also available.

### Save a topic over HTTP

Export `API_KEY` into the calling shell before running this example.

```bash
curl --fail-with-body http://127.0.0.1:8000/save_topic \
  -H "Authorization: Bearer ${API_KEY}" \
  -H "Content-Type: application/json" \
  --data '{"name":"Python Basics","content":"Python is a high-level programming language."}'
```

The title accepts 1–2,000 characters and content accepts 1–20,000 characters. Both require some non-whitespace text. The JSON body limit is 320 KiB. Long content is split into Notion-compatible rich text entries, preserving whitespace and Unicode.

A successful request returns HTTP 200 with `success`, `message`, `page_id` and `url`.

| Status | Meaning |
| --- | --- |
| 401 | The caller needs a valid HTTP API key. |
| 413 / 422 | The body is too large or its fields are invalid. |
| 429 | Notion rate limited the request. Respect `Retry-After` when present. |
| 502 | Notion rejected the request, was unreachable, or returned an invalid response. For persistent failures, check the connection's permissions and destination ID. |
| 503 | Notion is temporarily overloaded. Respect `Retry-After` when present. |
| 504 | The request to Notion timed out. |

The API sends each page write once. After a timeout, network failure, or invalid upstream response, check the destination before retrying because Notion may have created the page. [Notion request limits](https://developers.notion.com/reference/request-limits)

### Save a topic from the command line

```bash
python notion_service.py "Python Basics" "Python is a high-level programming language."
```

The CLI prints the page URL and returns a nonzero exit status on failure.

## Deploy with Docker

```bash
docker build -t notion-api .
docker run -d --name notion-api --restart unless-stopped \
  --env-file .env -p 127.0.0.1:8000:8000 notion-api
curl --fail http://127.0.0.1:8000/health
```

The image runs as a non-root user and includes a health check. For remote clients, put a TLS reverse proxy in front of the loopback listener. Supply the production credentials at runtime and verify one write to your intended Notion data source.

## Verify locally

```bash
python -m unittest discover -s tests -v
```

GitHub Actions runs the tests on Python 3.11 and 3.12, audits the pinned dependencies, and builds and smoke-tests the container. The tests use mocked Notion responses and require no workspace credentials.

To refresh the pinned dependencies, run `uv pip compile requirements.in --upgrade --universal --python-version 3.11 --no-annotate --output-file requirements.txt`, then run the checks again.
