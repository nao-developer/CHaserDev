import asyncio
import hashlib
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from server.battle_session_service import BattleSessionService
from server.map_generator import MapGenerationError, generate_competition_map
from server.map_service import dump_map_to_json
from server.models import BLOCK, Position
from server.session_service import MapInput, ProgramInput, SessionService
from server.websocket import WebSocketManager

HOST = "127.0.0.1"
PORT = 8000
STATIC_DIR = Path(__file__).parent / "static"
INDEX_HTML = STATIC_DIR / "index.html"
STATIC_ASSETS = (STATIC_DIR / "css" / "style.css", STATIC_DIR / "js" / "app.js")


def static_version() -> str:
    digest = hashlib.sha256()
    for asset in STATIC_ASSETS:
        digest.update(asset.read_bytes())
    return digest.hexdigest()[:12]


STATIC_VERSION = static_version()

websocket_manager = WebSocketManager()
battle_websocket_manager = WebSocketManager()
session_service = SessionService(websocket_manager)
battle_session_service = BattleSessionService(battle_websocket_manager)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    event_loop = asyncio.get_running_loop()
    session_service.set_event_loop(event_loop)
    battle_session_service.set_event_loop(event_loop)
    try:
        yield
    finally:
        session_service.shutdown()
        battle_session_service.shutdown()


app = FastAPI(title="CHaser Dev", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def prevent_stale_frontend_cache(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


class ProgramRequest(BaseModel):
    filename: str
    content: str


class MapRequest(BaseModel):
    filename: str
    content: str


class MapGenerationPosition(BaseModel):
    x: int = Field(strict=True)
    y: int = Field(strict=True)


class MapGenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    item_count: int = Field(strict=True)
    block_count: int = Field(strict=True)
    cool: MapGenerationPosition


@app.post("/api/map/generate")
def generate_map(request: MapGenerationRequest) -> dict[str, object]:
    try:
        generated = generate_competition_map(
            request.item_count,
            Position(x=request.cool.x, y=request.cool.y),
            block_count=request.block_count,
        )
    except MapGenerationError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error
    return {
        "pattern": "C",
        "item_count": request.item_count,
        "block_count": sum(row.count(BLOCK) for row in generated.grid),
        "map_json": dump_map_to_json(generated),
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/api/state")
def get_state() -> dict[str, object]:
    return session_service.snapshot()


@app.get("/api/battle/state")
def get_battle_state() -> dict[str, object]:
    return battle_session_service.snapshot()


@app.post("/api/program")
def load_program(request: ProgramRequest) -> dict[str, object]:
    return session_service.load_program(
        ProgramInput(filename=request.filename, content=request.content)
    )


@app.post("/api/battle/program/{side}")
def load_battle_program(side: str, request: ProgramRequest) -> dict[str, object]:
    try:
        return battle_session_service.load_program(
            side,
            ProgramInput(filename=request.filename, content=request.content),
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error)) from error


@app.post("/api/battle/map")
def load_battle_map(request: MapRequest) -> dict[str, object]:
    return battle_session_service.load_map(
        MapInput(filename=request.filename, content=request.content)
    )


@app.post("/api/map/validate")
def validate_map(request: MapRequest) -> dict[str, object]:
    return session_service.validate_map(
        MapInput(filename=request.filename, content=request.content)
    )


@app.post("/api/battle/map/validate")
def validate_battle_map(request: MapRequest) -> dict[str, object]:
    return battle_session_service.validate_map(
        MapInput(filename=request.filename, content=request.content)
    )


@app.post("/api/default-map")
def save_default_map(request: MapRequest) -> dict[str, object]:
    return session_service.save_default_map(
        MapInput(filename=request.filename, content=request.content)
    )


@app.post("/api/run")
def run_program() -> dict[str, object]:
    try:
        return session_service.start_run()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/battle/run")
def run_battle() -> dict[str, object]:
    try:
        return battle_session_service.start_run()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/pause")
def pause_program() -> dict[str, object]:
    try:
        return session_service.pause_run()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/battle/pause")
def pause_battle() -> dict[str, object]:
    try:
        return battle_session_service.pause_run()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/resume")
def resume_program() -> dict[str, object]:
    try:
        return session_service.resume_run()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/battle/resume")
def resume_battle() -> dict[str, object]:
    try:
        return battle_session_service.resume_run()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/stop")
def stop_program() -> dict[str, object]:
    return session_service.stop_run()


@app.post("/api/battle/stop")
def stop_battle() -> dict[str, object]:
    return battle_session_service.stop_run()


@app.post("/api/reset")
def reset_game() -> dict[str, object]:
    return session_service.reset_game()


@app.post("/api/battle/reset")
def reset_battle() -> dict[str, object]:
    return battle_session_service.reset_game()


@app.post("/api/step")
def step_program() -> dict[str, object]:
    try:
        return session_service.step_run()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/api/battle/step")
def step_battle() -> dict[str, object]:
    try:
        return battle_session_service.step_run()
    except RuntimeError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    await websocket_manager.connect(websocket)
    await websocket.send_json(session_service.snapshot())
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        websocket_manager.disconnect(websocket)


@app.websocket("/ws/battle")
async def battle_websocket_endpoint(websocket: WebSocket) -> None:
    await battle_websocket_manager.connect(websocket)
    await websocket.send_json(battle_session_service.snapshot())
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        battle_websocket_manager.disconnect(websocket)


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    content = INDEX_HTML.read_text(encoding="utf-8").replace("{{STATIC_VERSION}}", STATIC_VERSION)
    return HTMLResponse(content)


def main() -> None:
    uvicorn.run("app:app", host=HOST, port=PORT, ws="websockets")


if __name__ == "__main__":
    main()
