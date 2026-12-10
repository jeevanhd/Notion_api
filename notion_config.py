import os
from dataclasses import dataclass, field
from uuid import UUID

from dotenv import load_dotenv


class ConfigurationError(ValueError):
    """A missing or invalid deployment setting."""


def require_token(name: str, *, min_length: int = 1) -> str:
    value = os.environ.get(name, "").strip()
    if (
        len(value) < min_length
        or value.startswith("your_")
        or not value.isascii()
        or not value.isprintable()
        or " " in value
    ):
        raise ConfigurationError(f"Set {name} to a valid token of at least {min_length} characters.")
    return value


@dataclass(frozen=True)
class NotionSettings:
    token: str = field(repr=False)
    parent_type: str
    parent_id: str
    version: str
    title_property: str

    @classmethod
    def from_env(cls) -> "NotionSettings":
        load_dotenv(".env")
        token = require_token("NOTION_TOKEN")
        if os.environ.get("NOTION_DATA_SOURCE_ID", "").strip():
            id_key, parent_type, version = "NOTION_DATA_SOURCE_ID", "data_source_id", "2026-12-01"
            default_title = "title"
        else:
            id_key, parent_type, version = "DATABASE_ID", "database_id", "2022-06-28"
            default_title = "Name"

        try:
            parent_id = str(UUID(os.environ.get(id_key, "").strip()))
        except ValueError:
            raise ConfigurationError(f"Set {id_key} to a Notion UUID.") from None
        title_property = os.environ.get("NOTION_TITLE_PROPERTY", "").strip() or default_title
        return cls(token, parent_type, parent_id, version, title_property)


def api_token(notion: NotionSettings) -> bytes:
    token = require_token("API_KEY", min_length=32)
    if token == notion.token:
        raise ConfigurationError("Set API_KEY to a separate credential from NOTION_TOKEN.")
    return token.encode("ascii")
