import asyncio
import os
import sqlite3
import time
from contextlib import AsyncExitStack, asynccontextmanager, nullcontext
from pathlib import Path
from uuid import UUID

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError, ResponseValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from .database import database_path, initialize_database
from .discussion_engine import Clock, DiscussionManager, ExecutionStartError
from .discussion_model import DeepSeekDiscussionModel, DiscussionModel
from .errors import DiscussionNotFound, InvalidCursor, InvalidDiscussionState, public_error
from .execution_store import ExecutionStore
from .model import ModelFailure, RosterModel, open_deepseek_model
from .repository import DiscussionRepository
from .roster import RosterService
from .schemas import CreateDiscussion, DiscussionList, DiscussionListItem, DiscussionSnapshot, ErrorEnvelope
from .sse import STREAM_HEADERS, select_cursor, stream_events

URL = "/api/discussions"
MODEL_STATUS = {"MODEL_ERROR": 502, "MODEL_NOT_CONFIGURED": 503, "MODEL_TIMEOUT": 504}


def _error_response(status: int, code: str) -> JSONResponse:
    return JSONResponse(status_code=status, content=ErrorEnvelope(error=public_error(code)).model_dump())


def _document_errors(*statuses: int) -> dict:
    return {status: {"model": ErrorEnvelope} for status in statuses}


def create_app(
    *, db_path: Path | None = None, model: RosterModel | None = None, seed: bool = True,
    discussion_model: DiscussionModel | None = None, clock: Clock | None = None,
) -> FastAPI:
    path = db_path if db_path is not None else database_path()
    repository = DiscussionRepository(path)
    store = ExecutionStore(path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        await asyncio.to_thread(initialize_database, path, seed=seed)
        await asyncio.to_thread(store.recover_interrupted)
        api_key = os.environ.get("DEEPSEEK_API_KEY")
        model_context = open_deepseek_model(api_key) if model is None else nullcontext(model)
        async with AsyncExitStack() as resources:
            selected_model = resources.enter_context(model_context)
            selected_discussion_model = discussion_model
            if selected_discussion_model is None:
                client = await resources.enter_async_context(httpx.AsyncClient())
                selected_discussion_model = DeepSeekDiscussionModel(api_key, client)
            manager = DiscussionManager(store, repository, selected_discussion_model, clock or time.monotonic)
            app.state.roster_service = RosterService(selected_model, repository)
            app.state.discussion_manager = manager
            resources.push_async_callback(manager.close)
            yield

    app = FastAPI(title="AI Panel Studio", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request: Request, _error: RequestValidationError) -> JSONResponse:
        return _error_response(422, "INVALID_INPUT")

    @app.exception_handler(DiscussionNotFound)
    async def not_found(_request: Request, _error: DiscussionNotFound) -> JSONResponse:
        return _error_response(404, "DISCUSSION_NOT_FOUND")

    @app.exception_handler(InvalidDiscussionState)
    async def invalid_state(_request: Request, _error: InvalidDiscussionState) -> JSONResponse:
        return _error_response(409, "INVALID_DISCUSSION_STATE")

    @app.exception_handler(InvalidCursor)
    async def invalid_cursor(_request: Request, _error: InvalidCursor) -> JSONResponse:
        return _error_response(422, "INVALID_CURSOR")

    @app.exception_handler(ModelFailure)
    async def model_error(_request: Request, error: ModelFailure) -> JSONResponse:
        return _error_response(MODEL_STATUS[error.code], error.code)

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(ValidationError)
    @app.exception_handler(ResponseValidationError)
    @app.exception_handler(ExecutionStartError)
    async def internal_error(_request: Request, _error: Exception) -> JSONResponse:
        return _error_response(500, "INTERNAL_ERROR")

    @app.get(URL, responses=_document_errors(500))
    def list_discussions() -> DiscussionList:
        return DiscussionList(items=repository.list_active())

    @app.post(URL, status_code=201, responses=_document_errors(422, 502, 503, 504, 500))
    def create_discussion(payload: CreateDiscussion, request: Request) -> DiscussionSnapshot:
        return request.app.state.roster_service.create(payload)

    @app.get(URL + "/{id}", responses=_document_errors(404, 422, 500))
    def get_discussion(id: UUID) -> DiscussionSnapshot:
        snapshot = repository.get(str(id))
        if snapshot is None:
            raise DiscussionNotFound
        return snapshot

    @app.post(
        URL + "/{id}/start", status_code=202,
        responses={200: {"model": DiscussionListItem}, **_document_errors(404, 409, 422, 503, 500)},
    )
    async def start_discussion(id: UUID, request: Request, response: Response) -> DiscussionListItem:
        item, started = await request.app.state.discussion_manager.start(str(id))
        if not started:
            response.status_code = 200
        return item

    @app.get(
        URL + "/{id}/events", response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}, 204: {}, **_document_errors(404, 409, 422, 500)},
    )
    async def discussion_events(id: UUID, request: Request, after: str = "0") -> Response:
        room = str(id)
        cursor = select_cursor(request.headers.get("Last-Event-ID"), after)
        batch = await asyncio.to_thread(store.read_event_batch, room, cursor)
        if batch.terminal and cursor == batch.last_event_id:
            return Response(status_code=204, headers=STREAM_HEADERS)
        return StreamingResponse(
            stream_events(request, store, room, cursor, batch),
            media_type="text/event-stream", headers=STREAM_HEADERS,
        )

    return app


app = create_app()
