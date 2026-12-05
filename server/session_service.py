import asyncio
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from server.game_engine import LOOK_CENTER_DISTANCE, ActionRecord, GameEngine
from server.map_service import (
    MapImportError,
    dump_map_to_json,
    load_default_map,
    load_map_from_json_text,
    save_map_to_path,
)
from server.models import MAP_HEIGHT, MAP_WIDTH, START, CellValue, MapData, Position
from server.paths import DEFAULT_MAP_PATH
from server.runner_service import RunnerConfig, RunnerHandle, RunnerResult, RunnerService
from server.websocket import WebSocketManager

DIRECTION_DELTAS: dict[str, Position] = {
    "up": Position(x=0, y=-1),
    "right": Position(x=1, y=0),
    "down": Position(x=0, y=1),
    "left": Position(x=-1, y=0),
}


@dataclass(frozen=True)
class ProgramInput:
    filename: str
    content: str


@dataclass(frozen=True)
class MapInput:
    filename: str
    content: str


class SessionService:
    def __init__(
        self,
        websocket_manager: WebSocketManager,
        runner_service: RunnerService | None = None,
    ) -> None:
        self._websocket_manager = websocket_manager
        self._runner_service = runner_service or RunnerService(RunnerConfig(timeout_seconds=10))
        self._lock = threading.Lock()
        self._map_data = load_default_map()
        self._program: ProgramInput | None = None
        self._status = "READY"
        self._runner_status = ""
        self._message = ""
        self._stdout = ""
        self._stderr = ""
        self._history: list[dict[str, Any]] = []
        self._engine: GameEngine | None = None
        self._handle: RunnerHandle | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._run_id = 0

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def shutdown(self) -> None:
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            self._reset_game_locked(clear_logs=False)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            engine = self._engine
            if self._handle is not None:
                engine = self._handle.engine
                self._stdout = self._handle.stdout
                self._stderr = self._handle.stderr
                self._sync_handle_state_locked()
            return self._build_snapshot_locked(engine)

    def load_program(self, program: ProgramInput) -> dict[str, Any]:
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            self._program = ProgramInput(
                filename=Path(program.filename).name or "uploaded.py", content=program.content
            )
            self._reset_game_locked(clear_logs=True)
            self._set_stdout_message_locked("pyファイルロード完了")
            snapshot = self._build_snapshot_locked(None)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def validate_map(self, map_input: MapInput) -> dict[str, Any]:
        try:
            map_data = load_map_from_json_text(
                map_input.content,
                name=Path(map_input.filename).name or "editor.json",
            )
        except MapImportError as error:
            return {
                "ok": False,
                "message": str(error),
                "position": _serialize_optional_position(error.position),
            }
        return {
            "ok": True,
            "message": "",
            "map_name": map_data.name,
            "start": _serialize_position(map_data.start),
        }

    def save_default_map(self, map_input: MapInput) -> dict[str, Any]:
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            try:
                map_data = load_map_from_json_text(
                    map_input.content,
                    name=Path(map_input.filename).name or "default.json",
                )
                save_map_to_path(map_data, DEFAULT_MAP_PATH)
                self._map_data = MapData(
                    name=DEFAULT_MAP_PATH.name,
                    grid=map_data.grid,
                    start=map_data.start,
                    opponent_start=map_data.opponent_start,
                    turn_limit=map_data.turn_limit,
                    declared_cool_start=map_data.declared_cool_start,
                    declared_hot_start=map_data.declared_hot_start,
                )
                self._reset_game_locked(clear_logs=True)
                self._set_stdout_message_locked("マップファイルロード完了")
            except MapImportError as error:
                self._reset_game_locked(clear_logs=False)
                self._status = "READY"
                self._runner_status = "MAP_ERROR"
                self._message = str(error)
            snapshot = self._build_snapshot_locked(None)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def start_run(self) -> dict[str, Any]:
        return self._start_run(start_paused=False, step_once=False)

    def pause_run(self) -> dict[str, Any]:
        with self._lock:
            if self._handle is None or self._status != "RUNNING":
                raise RuntimeError("実行中ではありません。")
            self._handle.pause()
            self._status = "PAUSED"
            self._runner_status = "PAUSED"
            self._message = "一時停止中です。"
            snapshot = self._build_snapshot_locked(self._handle.engine)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def resume_run(self) -> dict[str, Any]:
        with self._lock:
            if self._handle is None or self._status != "PAUSED":
                raise RuntimeError("一時停止中ではありません。")
            self._handle.resume()
            self._status = "RUNNING"
            self._runner_status = "RUNNING"
            self._message = ""
            snapshot = self._build_snapshot_locked(self._handle.engine)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def stop_run(self) -> dict[str, Any]:
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            self._reset_game_locked(clear_logs=False)
            self._append_stdout_message_locked("ゲームを終了しました")
            snapshot = self._build_snapshot_locked(None)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def reset_game(self) -> dict[str, Any]:
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            self._reset_game_locked(clear_logs=True)
            snapshot = self._build_snapshot_locked(None)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def step_run(self) -> dict[str, Any]:
        with self._lock:
            if self._status == "READY":
                should_start = True
            else:
                should_start = False
            if should_start:
                pass
            elif self._handle is None or self._status != "PAUSED":
                raise RuntimeError("1命令実行は READY または PAUSED でのみ実行できます。")
            else:
                self._handle.step()
                self._status = "PAUSED"
                self._runner_status = "PAUSED"
                self._message = "1命令を実行しました。"
                snapshot = self._build_snapshot_locked(self._handle.engine)
        if should_start:
            return self._start_run(start_paused=True, step_once=True)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def _start_run(self, *, start_paused: bool, step_once: bool) -> dict[str, Any]:
        with self._lock:
            if self._status == "RUNNING":
                raise RuntimeError("すでに実行中です。")
            program = self._program
            if program is None:
                raise RuntimeError("プログラムを読み込んでください。")
            self._run_id += 1
            run_id = self._run_id
            self._status = "PAUSED" if start_paused else "RUNNING"
            self._runner_status = "PAUSED" if start_paused else "RUNNING"
            self._message = ""
            self._stdout = ""
            self._stderr = ""
            self._history = []
            self._engine = GameEngine(self._map_data)
            self._handle = None
            snapshot = self._build_snapshot_locked(self._engine)
        self._broadcast_from_thread(snapshot)
        thread = threading.Thread(
            target=self._run_program,
            kwargs={
                "run_id": run_id,
                "program": program,
                "start_paused": start_paused,
                "step_once": step_once,
            },
            name="chaser-web-runner",
            daemon=True,
        )
        thread.start()
        return snapshot

    def _run_program(
        self, *, run_id: int, program: ProgramInput, start_paused: bool, step_once: bool
    ) -> None:
        with tempfile.TemporaryDirectory(prefix="chaser-local-tester-") as temp_dir:
            script_path = Path(temp_dir) / program.filename
            script_path.write_text(program.content, encoding="utf-8")
            try:
                handle = self._runner_service.start(
                    script_path,
                    self._map_data,
                    start_paused=True,
                    on_update=lambda: self._broadcast_current_for_run(run_id),
                )
            except Exception as error:
                self._finish_with_error(run_id, error)
                return

            with self._lock:
                if run_id != self._run_id:
                    handle.terminate()
                    return
                self._handle = handle
                if step_once or not start_paused:
                    handle.release_start_gate(step_once=step_once)
            self._broadcast_current()

            while handle.is_running():
                time.sleep(0.1)
                self._broadcast_current()

            result = handle.wait(timeout_seconds=0)
            self._apply_result(run_id, result)

    def _finish_with_error(self, run_id: int, error: Exception) -> None:
        with self._lock:
            if run_id != self._run_id:
                return
            self._status = "ERROR"
            self._runner_status = error.__class__.__name__
            self._message = str(error)
            snapshot = self._build_snapshot_locked(self._engine)
        self._broadcast_from_thread(snapshot)

    def _apply_result(self, run_id: int, result: RunnerResult) -> None:
        with self._lock:
            if run_id != self._run_id:
                return
            self._engine = result.engine
            self._handle = None
            self._stdout = result.stdout
            self._stderr = result.stderr
            self._history = [_serialize_history(record) for record in result.engine.history]
            self._runner_status = result.status
            self._message = result.message
            self._status = _ui_status_from_runner_status(result.status)
            if _completed_by_collecting_all_items(result):
                self._append_stdout_message_locked("全アイテム取得完了")
            snapshot = self._build_snapshot_locked(self._engine)
        self._broadcast_from_thread(snapshot)

    def _terminate_locked(self) -> None:
        if self._handle is not None:
            self._handle.terminate()
            self._stdout = self._handle.stdout
            self._stderr = self._handle.stderr
            self._history = [_serialize_history(record) for record in self._handle.engine.history]
            self._handle = None

    def _reset_game_locked(self, *, clear_logs: bool) -> None:
        self._status = "READY"
        self._runner_status = ""
        self._message = ""
        self._engine = None
        if clear_logs:
            self._stdout = ""
            self._stderr = ""
            self._history = []

    def _set_stdout_message_locked(self, message: str) -> None:
        self._stdout = f"{message}\n"

    def _append_stdout_message_locked(self, message: str) -> None:
        if self._stdout and not self._stdout.endswith("\n"):
            self._stdout += "\n"
        self._stdout += f"{message}\n"

    def _broadcast_current(self) -> None:
        self._broadcast_from_thread(self.snapshot())

    def _broadcast_current_for_run(self, run_id: int) -> None:
        with self._lock:
            if run_id != self._run_id:
                return
        self._broadcast_current()

    def _broadcast_from_thread(self, snapshot: dict[str, Any]) -> None:
        if self._loop is None or self._loop.is_closed():
            return
        coroutine = self._websocket_manager.broadcast(snapshot)
        try:
            asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        except RuntimeError:
            coroutine.close()

    def _sync_handle_state_locked(self) -> None:
        if self._handle is None:
            return
        if self._handle.is_paused() and self._status == "RUNNING":
            self._status = "PAUSED"
            self._runner_status = "PAUSED"

    def _build_snapshot_locked(self, engine: GameEngine | None) -> dict[str, Any]:
        return {
            "status": self._status,
            "runner_status": self._runner_status,
            "message": self._message,
            "turn": engine.turn if engine is not None else 0,
            "turn_limit": self._runner_service.max_turns,
            "remaining_turns": max(
                self._runner_service.max_turns - (engine.turn if engine is not None else 0), 0
            ),
            "position": _serialize_position(
                engine.position if engine is not None else self._map_data.start
            ),
            "score": engine.score if engine is not None else 0,
            "items": engine.acquired_items if engine is not None else 0,
            "last_command": engine.last_command or "-" if engine is not None else "-",
            "program_name": self._program.filename if self._program is not None else "-",
            "program_ready": self._program is not None,
            "map_name": self._map_data.name,
            "board": _board_for_display(self._map_data, engine),
            "stdout": self._stdout,
            "stderr": self._stderr,
            "history": [_serialize_history(record) for record in engine.history]
            if engine is not None
            else self._history,
            "highlight": _highlight_for_display(engine),
            "map_json": dump_map_to_json(self._map_data),
        }


def _ui_status_from_runner_status(runner_status: str) -> str:
    if runner_status == "COMPLETED":
        return "COMPLETED"
    if runner_status == "SELF_DESTRUCTED":
        return "SELF_DESTRUCTED"
    return "ERROR"


def _completed_by_collecting_all_items(result: RunnerResult) -> bool:
    return (
        result.status == "COMPLETED"
        and result.engine.total_items > 0
        and result.engine.acquired_items >= result.engine.total_items
    )


def _board_for_display(map_data: MapData, engine: GameEngine | None) -> list[list[CellValue]]:
    grid = [list(row) for row in map_data.grid]
    if engine is not None:
        grid = [row.copy() for row in engine.board]
        grid[engine.position.y][engine.position.x] = START
    return grid


def _serialize_history(record: ActionRecord) -> dict[str, Any]:
    return {
        "turn": record.turn,
        "command": record.command,
        "direction": record.direction,
        "position": _serialize_position(record.position),
        "result": list(record.result) if record.result is not None else None,
        "message": record.message,
    }


def _highlight_for_display(engine: GameEngine | None) -> dict[str, Any] | None:
    if engine is None or not engine.history:
        return None
    record = engine.history[-1]
    if record.command not in {"look", "search"} or record.direction is None:
        return None
    delta = DIRECTION_DELTAS[record.direction]
    if record.command == "look":
        center = Position(
            x=record.position.x + delta.x * LOOK_CENTER_DISTANCE,
            y=record.position.y + delta.y * LOOK_CENTER_DISTANCE,
        )
        cells = [
            Position(x=center.x + dx, y=center.y + dy) for dy in (-1, 0, 1) for dx in (-1, 0, 1)
        ]
    else:
        cells = [
            Position(
                x=record.position.x + delta.x * step,
                y=record.position.y + delta.y * step,
            )
            for step in range(1, 10)
        ]
    return {
        "command": record.command,
        "cells": [_serialize_position(cell) for cell in cells if _is_board_position(cell)],
    }


def _is_board_position(position: Position) -> bool:
    return 0 <= position.x < MAP_WIDTH and 0 <= position.y < MAP_HEIGHT


def _serialize_position(position: Position) -> dict[str, int]:
    return {"x": position.x, "y": position.y}


def _serialize_optional_position(position: Position | None) -> dict[str, int] | None:
    if position is None:
        return None
    return _serialize_position(position)
