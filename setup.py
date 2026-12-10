#!/usr/bin/env python3
"""Create and validate the local Notion API configuration."""

from pathlib import Path

from notion_config import ConfigurationError, NotionSettings, api_token


def main() -> int:
    env_file = Path(".env")
    if not env_file.exists():
        example = Path(".env.example").read_text(encoding="utf-8")
        env_file.touch(mode=0o600, exist_ok=False)
        env_file.write_text(example, encoding="utf-8")
        print("Created .env. Fill in the Notion settings and API_KEY.")

    try:
        api_token(NotionSettings.from_env())
    except ConfigurationError as exc:
        print(exc)
        return 1

    print("Configuration is ready. Start with python -m uvicorn notion_api:app --reload.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
