import secrets
from contextlib import asynccontextmanager
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from starlette.types import ASGIApp, Receive, Scope, Send

from notion_config import NotionSettings, api_token
from notion_service import NotionError, Topic, make_client, save_topic

VERSION = "1.1.0"
MAX_BODY_BYTES = 320 * 1024
bearer = HTTPBearer(auto_error=False)


class PostBodyLimit:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return

        size = 0

        async def receive_limited():
            nonlocal size
            message = await receive()
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > MAX_BODY_BYTES:
                    raise HTTPException(413, detail="Request body is too large.")
            return message

        await self.app(scope, receive_limited, send)


class SuccessResponse(BaseModel):
    success: bool = True
    message: str
    page_id: str
    url: str


def authorize(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    if credentials is None or not secrets.compare_digest(
        credentials.credentials.encode("utf-8"), request.app.state.api_token
    ):
        raise HTTPException(
            401,
            detail="Valid API credentials required.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def create_app(*, notion_transport: httpx.BaseTransport | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI):
        settings = NotionSettings.from_env()
        application.state.settings = settings
        application.state.api_token = api_token(settings)
        with make_client(settings, transport=notion_transport) as client:
            application.state.notion = client
            yield

    application = FastAPI(
        title="Notion Integration API",
        description="Save topics to a Notion data source.",
        version=VERSION,
        lifespan=lifespan,
    )
    application.add_middleware(PostBodyLimit)

    @application.exception_handler(RequestValidationError)
    async def validation_error(_request: Request, exc: RequestValidationError):
        # The default handler echoes the submitted input and can expose topic content.
        errors = [{"loc": err["loc"], "msg": err["msg"], "type": err["type"]} for err in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    @application.get("/", tags=["General"])
    def home():
        return {"message": "Welcome to Notion Integration API", "status": "active"}

    @application.get("/health", tags=["General"])
    def health_check():
        return {"status": "healthy", "service": "notion-integration-api"}

    @application.get("/info", tags=["General"])
    def api_info():
        return {
            "name": "Notion Integration API",
            "version": VERSION,
            "description": "API for saving topics to Notion",
            "endpoints": {
                "GET /": "Welcome message",
                "GET /health": "Health check",
                "GET /info": "API information",
                "POST /save_topic": "Save a topic to Notion",
                "GET /docs": "Interactive API documentation",
            },
            "documentation": "/docs",
        }

    @application.post(
        "/save_topic",
        response_model=SuccessResponse,
        tags=["Topics"],
        dependencies=[Depends(authorize)],
        responses={
            401: {"description": "A valid API key is required"},
            413: {"description": "Request body is too large"},
            429: {"description": "Notion rate limited the request"},
            502: {"description": "Notion could not create the page"},
            503: {"description": "Notion is temporarily overloaded"},
            504: {"description": "Notion did not reply in time"},
        },
    )
    def save_topic_endpoint(topic: Topic, request: Request):
        """Create a page with the given title and plain text."""
        state = request.app.state
        try:
            return save_topic(topic, state.settings, state.notion)
        except NotionError as exc:
            headers = {"Retry-After": exc.retry_after} if exc.retry_after is not None else None
            raise HTTPException(exc.status, detail=exc.detail(), headers=headers) from None

    return application


app = create_app()
