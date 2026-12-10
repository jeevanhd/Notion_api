import json
import os
import unittest
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx

from notion_api import MAX_BODY_BYTES, create_app
from notion_config import ConfigurationError, NotionSettings
from notion_service import MAX_CONTENT_LENGTH, saveToNotion

PARENT_ID = "4a807695-4984-4cf5-8bfc-72c285fd132c"
TOKEN = "notion-integration-test-token"
KEY = "caller-api-key-for-local-automated-tests"
AUTH = {"Authorization": f"Bearer {KEY}"}
TOPIC = {"name": "A topic", "content": "Sample notes"}
PAGE = {"id": "created-page", "url": "https://www.notion.so/created-page"}


@asynccontextmanager
async def api_client(transport=None):
    app = create_app(notion_transport=transport)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver") as client,
    ):
        yield client


class ApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"NOTION_TOKEN": TOKEN, "NOTION_DATA_SOURCE_ID": PARENT_ID, "API_KEY": KEY}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        dotenv = patch("notion_config.load_dotenv")
        dotenv.start()
        self.addCleanup(dotenv.stop)

    async def test_authentication_does_not_consume_notion_writes(self):
        transport = httpx.MockTransport(lambda _request: self.fail("Unexpected request to Notion"))
        async with api_client(transport) as client:
            self.assertEqual((await client.get("/health")).status_code, 200)
            self.assertEqual((await client.get("/docs")).status_code, 200)
            for headers in ({}, {"Authorization": "Bearer wrong-key"}, {"Authorization": f"Bearer {TOKEN}"}):
                response = await client.post("/save_topic", json=TOPIC, headers=headers)
                self.assertEqual(response.status_code, 401)
                self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")

    async def test_create_page_matches_current_notion_contract_and_preserves_text(self):
        content = "a" * 1999 + "🌿" * 1001 + "\nA second line.  "

        def respond(request):
            self.assertEqual(str(request.url), "https://api.notion.com/v1/pages")
            self.assertEqual(request.headers["Authorization"], f"Bearer {TOKEN}")
            self.assertEqual(request.headers["Notion-Version"], "2026-12-01")
            payload = json.loads(request.content)
            self.assertEqual(payload["parent"], {"type": "data_source_id", "data_source_id": PARENT_ID})
            self.assertEqual(payload["properties"]["title"]["title"][0]["text"]["content"], TOPIC["name"])
            parts = [item["text"]["content"] for item in payload["children"][0]["paragraph"]["rich_text"]]
            self.assertEqual("".join(parts), content)
            self.assertTrue(all(len(part.encode("utf-16-le")) // 2 <= 2000 for part in parts))
            return httpx.Response(201, json=PAGE)

        async with api_client(httpx.MockTransport(respond)) as client:
            response = await client.post("/save_topic", json={**TOPIC, "content": content}, headers=AUTH)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "success": True,
            "message": "Page created successfully!",
            "page_id": PAGE["id"],
            "url": PAGE["url"],
        })

    async def test_legacy_database_config_uses_the_existing_version_and_title(self):
        del os.environ["NOTION_DATA_SOURCE_ID"]
        os.environ["DATABASE_ID"] = PARENT_ID.replace("-", "")

        def respond(request):
            payload = json.loads(request.content)
            self.assertEqual(request.headers["Notion-Version"], "2022-06-28")
            self.assertEqual(payload["parent"], {"type": "database_id", "database_id": PARENT_ID})
            self.assertIn("Name", payload["properties"])
            return httpx.Response(200, json=PAGE)

        async with api_client(httpx.MockTransport(respond)) as client:
            response = await client.post("/save_topic", json=TOPIC, headers=AUTH)
            self.assertEqual(response.status_code, 200)

    async def test_input_is_bounded_and_validation_does_not_echo_content(self):
        transport = httpx.MockTransport(lambda _request: self.fail("Unexpected request to Notion"))
        async with api_client(transport) as client:
            for payload in (
                {"name": " ", "content": "private-notes"},
                {"name": "Topic", "content": "private-notes" + "x" * MAX_CONTENT_LENGTH},
                {"name": "Topic", "content": "\ud800"},
            ):
                response = await client.post(
                    "/save_topic", content=json.dumps(payload), headers={**AUTH, "Content-Type": "application/json"}
                )
                self.assertEqual(response.status_code, 422)
                self.assertNotIn("private-notes", response.text)

            async def oversized():
                yield b" " * MAX_BODY_BYTES
                yield b" "

            response = await client.post("/save_topic", content=oversized(), headers={**AUTH, "Content-Type": "application/json"})
            self.assertEqual(response.status_code, 413)

    async def test_errors_are_sanitized_and_the_write_is_attempted_once(self):
        cases = (
            (httpx.Response(429, text="private-upstream-data", headers={"Retry-After": "47"}), 429, "47"),
            (httpx.Response(529, text="private-upstream-data", headers={"Retry-After": "110"}), 503, "110"),
            (httpx.Response(400, text="private-upstream-data"), 502, None),
            (httpx.Response(401, text="private-upstream-data"), 502, None),
            (httpx.Response(200, text="private-upstream-data"), 502, None),
            (httpx.ReadTimeout("private-upstream-data"), 504, None),
        )
        for upstream, status, retry_after in cases:
            with self.subTest(status=status):
                calls = []

                def respond(request):
                    calls.append(request)
                    if isinstance(upstream, Exception):
                        raise upstream
                    return upstream

                async with api_client(httpx.MockTransport(respond)) as client:
                    response = await client.post("/save_topic", json=TOPIC, headers=AUTH)
                self.assertEqual(response.status_code, status)
                self.assertEqual(response.headers.get("Retry-After"), retry_after)
                self.assertFalse(response.json()["detail"]["success"])
                self.assertNotIn("private-upstream-data", response.text)
                self.assertEqual(len(calls), 1)

    async def test_startup_requires_a_separate_api_credential(self):
        for value in ("", TOKEN + "x" * 32):
            os.environ["API_KEY"] = value
            if value:
                os.environ["NOTION_TOKEN"] = value
            with self.assertRaisesRegex(ConfigurationError, "API_KEY"):
                async with api_client():
                    self.fail("App started without valid authentication configuration")

    def test_direct_call_works_without_an_http_server_api_key(self):
        del os.environ["API_KEY"]
        settings = NotionSettings.from_env()
        client = httpx.Client(
            base_url="https://api.notion.com/v1/", transport=httpx.MockTransport(lambda _: httpx.Response(200, json=PAGE))
        )
        with patch("notion_service.make_client", return_value=client) as factory:
            result = saveToNotion(TOPIC["name"], TOPIC["content"])
        factory.assert_called_once_with(settings)
        self.assertEqual(result["page_id"], PAGE["id"])
        self.assertTrue(client.is_closed)
