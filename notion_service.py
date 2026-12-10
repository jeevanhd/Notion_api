import argparse
import logging
from collections.abc import Iterator

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from notion_config import ConfigurationError, NotionSettings

logger = logging.getLogger(__name__)

MAX_CONTENT_LENGTH = 20_000
MAX_RICH_TEXT_LENGTH = 2_000


class Topic(BaseModel):
    model_config = ConfigDict(json_schema_extra={
        "examples": [{"name": "Python Basics", "content": "Python is a high-level programming language."}]
    })
    name: str = Field(min_length=1, max_length=MAX_RICH_TEXT_LENGTH)
    content: str = Field(min_length=1, max_length=MAX_CONTENT_LENGTH)

    @field_validator("name", "content")
    @classmethod
    def check_text(cls, text: str) -> str:
        if not text.strip():
            raise ValueError("Text must contain non-whitespace characters")
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Text must be valid Unicode") from None
        return text


class NotionError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retry_after: str | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.retry_after = retry_after

    def detail(self) -> dict:
        return {"success": False, "message": str(self), "error_type": self.code}


def rich_text(text: str) -> Iterator[dict]:
    """Keep each Notion rich-text object within 2,000 UTF-16 code units."""
    units = 0
    start = 0
    for end, char in enumerate(text):
        width = 2 if ord(char) > 0xFFFF else 1
        if units + width > MAX_RICH_TEXT_LENGTH:
            yield {"type": "text", "text": {"content": text[start:end]}}
            start = end
            units = 0
        units += width
    if start < len(text):
        yield {"type": "text", "text": {"content": text[start:]}}


def make_client(settings: NotionSettings, *, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        base_url="https://api.notion.com/v1/",
        headers={"Authorization": f"Bearer {settings.token}", "Notion-Version": settings.version},
        timeout=httpx.Timeout(10.0, connect=3.0, pool=3.0),
        limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
        follow_redirects=False,
        transport=transport,
    )


def save_topic(topic: Topic, settings: NotionSettings, client: httpx.Client) -> dict:
    payload = {
        "parent": {"type": settings.parent_type, settings.parent_type: settings.parent_id},
        "properties": {
            settings.title_property: {"title": list(rich_text(topic.name))}
        },
        "children": [{
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": list(rich_text(topic.content))},
        }],
    }

    try:
        response = client.post("pages", json=payload)
    except httpx.TimeoutException:
        logger.warning("Notion request timed out")
        raise NotionError(504, "NotionTimeout", "Notion did not respond in time.") from None
    except httpx.RequestError:
        logger.warning("Could not complete Notion request")
        raise NotionError(502, "NotionUnavailable", "Could not reach Notion.") from None

    if response.status_code in (429, 529):
        retry_after = response.headers.get("Retry-After", "")
        if not (retry_after.isascii() and retry_after.isdecimal()):
            retry_after = None
        logger.warning("Notion deferred a page write (status=%s)", response.status_code)
        if response.status_code == 429:
            raise NotionError(429, "NotionRateLimited", "Notion rate limited this request.", retry_after=retry_after)
        raise NotionError(503, "NotionOverloaded", "Notion is temporarily overloaded.", retry_after=retry_after)

    if response.status_code not in (200, 201):
        logger.warning("Notion rejected a page write (status=%s)", response.status_code)
        raise NotionError(502, "NotionRejected", "Notion could not create the page.")

    try:
        page = response.json()
        if isinstance(page, dict) and all(isinstance(page.get(key), str) and page[key] for key in ("id", "url")):
            return {
                "success": True,
                "status_code": response.status_code,
                "message": "Page created successfully!",
                "page_id": page["id"],
                "url": page["url"],
            }
    except ValueError:
        pass
    logger.warning("Notion returned an invalid page response")
    raise NotionError(502, "NotionInvalidResponse", "Notion returned an invalid page response.")


def saveToNotion(topic_name: str, topic_content: str) -> dict:
    """Create a page using the original direct-call and CLI entry point."""
    try:
        topic = Topic(name=topic_name, content=topic_content)
        settings = NotionSettings.from_env()
        with make_client(settings) as client:
            return save_topic(topic, settings, client)
    except ValidationError:
        return {"success": False, "status_code": 422, "error_type": "InvalidTopic", "message": "Check the topic text and length."}
    except ConfigurationError as exc:
        return {"success": False, "status_code": 503, "error_type": "ConfigurationError", "message": str(exc)}
    except NotionError as exc:
        return {"status_code": exc.status, **exc.detail()}


def main() -> int:
    parser = argparse.ArgumentParser(description="Save a topic directly to Notion.")
    parser.add_argument("name", help="Topic title")
    parser.add_argument("content", help="Topic content")
    args = parser.parse_args()
    result = saveToNotion(args.name, args.content)
    if not result["success"]:
        parser.exit(1, f"{result['message']}\n")
    print(result["message"])
    print(result["url"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
