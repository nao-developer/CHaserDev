import asyncio
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from server.battle_engine import (
    BattleActionRecord,
    BattleGameEngine,
    BattleWinner,
    PlayerSide,
)
from server.battle_runner_service import (
    PLAYER_SIDES,
    BattleProgramOutput,
    BattleRunnerHandle,
    BattleRunnerResult,
    BattleRunnerService,
)
from server.game_engine import DIRECTIONS, LOOK_CENTER_DISTANCE
from server.map_service import (
    BattleMapValidationError,
    MapImportError,
    dump_map_to_json,
    load_default_map,
    load_map_from_json_text,
    validate_battle_map,
)
from server.models import CellValue, MapData, Position
from server.runner_service import RunnerConfig
from server.session_service import MapInput, ProgramInput
from server.websocket import WebSocketManager


@dataclass(frozen=True)
class BattleProgram:
    name: str
    source: str
    syntax_error: str = ""

    @property
    def syntax_ok(self) -> bool:
        return self.syntax_error == ""


class BattleSessionService:
    def __init__(
        self,
        websocket_manager: WebSocketManager,
        runner_service: BattleRunnerService | None = None,
    ) -> None:
        self._websocket_manager = websocket_manager
        self._runner_service = runner_service or BattleRunnerService(
            RunnerConfig(timeout_seconds=10)
        )
        self._lock = threading.Lock()
        self._map_data = load_default_map()
        self._map_error = _battle_map_error(self._map_data)
        self._programs: dict[PlayerSide, BattleProgram | None] = {
            "COOL": None,
            "HOT": None,
        }
        self._status = "READY"
        self._runner_status = ""
        self._message = ""
        self._system_stdout = ""
        self._outputs = _empty_outputs()
        self._player_statuses: dict[PlayerSide, str] = {"COOL": "", "HOT": ""}
        self._history: list[dict[str, Any]] = []
        self._engine: BattleGameEngine | None = None
        self._handle: BattleRunnerHandle | None = None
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
            outputs = self._outputs
            if self._handle is not None:
                self._sync_handle_state_locked()
                engine = self._handle.capture_engine()
                outputs = {
                    side: BattleProgramOutput(
                        return_code=None,
                        stdout=self._handle.stdout(side),
                        stderr=self._handle.stderr(side),
                    )
                    for side in PLAYER_SIDES
                }
            return self._build_snapshot_locked(engine, outputs)

    def load_program(self, side: str, program_input: ProgramInput) -> dict[str, Any]:
        player_side = _validate_side(side)
        name = Path(program_input.filename).name or f"{player_side.lower()}.py"
        syntax_error = _check_source(program_input.content, name)
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            self._programs[player_side] = BattleProgram(
                name=name,
                source=program_input.content,
                syntax_error=syntax_error,
            )
            self._reset_game_locked(clear_logs=True)
            if syntax_error:
                self._runner_status = "SYNTAX_ERROR"
                self._player_statuses[player_side] = "SYNTAX_ERROR"
                self._outputs[player_side] = BattleProgramOutput(
                    return_code=None,
                    stdout="",
                    stderr=syntax_error,
                )
                self._message = syntax_error
            else:
                self._set_system_stdout_locked(f"{player_side} pyファイルロード完了")
            snapshot = self._build_snapshot_locked(None, self._outputs)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def load_map(self, map_input: MapInput) -> dict[str, Any]:
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            try:
                map_data = load_map_from_json_text(
                    map_input.content,
                    name=Path(map_input.filename).name or "uploaded.json",
                )
                validate_battle_map(map_data)
                self._map_data = map_data
                self._map_error = ""
                self._reset_game_locked(clear_logs=True)
                self._set_system_stdout_locked("マップファイルロード完了")
            except MapImportError as error:
                self._reset_game_locked(clear_logs=False)
                self._runner_status = "MAP_ERROR"
                self._message = str(error)
            snapshot = self._build_snapshot_locked(None, self._outputs)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def validate_map(self, map_input: MapInput) -> dict[str, Any]:
        try:
            map_data = load_map_from_json_text(
                map_input.content,
                name=Path(map_input.filename).name or "battle.json",
            )
            validate_battle_map(map_data)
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
            "cool_start": _serialize_position(map_data.start),
            "hot_start": _serialize_optional_position(map_data.opponent_start),
            "turn_limit": map_data.turn_limit,
        }

    def start_run(self) -> dict[str, Any]:
        return self._start_run(start_paused=False, step_once=False)

    def pause_run(self) -> dict[str, Any]:
        with self._lock:
            if self._handle is None or self._status != "RUNNING":
                raise RuntimeError("対戦は実行中ではありません。")
            self._handle.pause()
            self._status = "PAUSED"
            self._runner_status = "PAUSED"
            self._player_statuses = {"COOL": "PAUSED", "HOT": "PAUSED"}
            self._message = "一時停止中です。"
            snapshot = self._snapshot_from_handle_locked()
        self._broadcast_from_thread(snapshot)
        return snapshot

    def resume_run(self) -> dict[str, Any]:
        with self._lock:
            if self._handle is None or self._status != "PAUSED":
                raise RuntimeError("対戦は一時停止中ではありません。")
            self._handle.resume()
            self._status = "RUNNING"
            self._runner_status = "RUNNING"
            self._player_statuses = {"COOL": "RUNNING", "HOT": "RUNNING"}
            self._message = ""
            snapshot = self._snapshot_from_handle_locked()
        self._broadcast_from_thread(snapshot)
        return snapshot

    def step_run(self) -> dict[str, Any]:
        with self._lock:
            should_start = self._status == "READY"
            if not should_start:
                if self._handle is None or self._status != "PAUSED":
                    raise RuntimeError("1行動実行は READY または PAUSED でのみ実行できます。")
                self._handle.step()
                self._message = "1行動を実行しました。"
                snapshot = self._snapshot_from_handle_locked()
        if should_start:
            return self._start_run(start_paused=True, step_once=True)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def stop_run(self) -> dict[str, Any]:
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            self._reset_game_locked(clear_logs=False)
            self._append_system_stdout_locked("ゲームを終了しました")
            snapshot = self._build_snapshot_locked(None, self._outputs)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def reset_game(self) -> dict[str, Any]:
        with self._lock:
            self._terminate_locked()
            self._run_id += 1
            self._reset_game_locked(clear_logs=True)
            snapshot = self._build_snapshot_locked(None, self._outputs)
        self._broadcast_from_thread(snapshot)
        return snapshot

    def _start_run(self, *, start_paused: bool, step_once: bool) -> dict[str, Any]:
        with self._lock:
            if self._status in {"RUNNING", "PAUSED"}:
                raise RuntimeError("対戦はすでに開始されています。")
            self._validate_start_locked()
            self._run_id += 1
            run_id = self._run_id
            self._status = "PAUSED" if start_paused else "RUNNING"
            self._runner_status = "PAUSED" if start_paused else "RUNNING"
            player_status = "PAUSED" if start_paused else "RUNNING"
            self._player_statuses = {"COOL": player_status, "HOT": player_status}
            self._message = ""
            self._system_stdout = ""
            self._outputs = _empty_outputs()
            self._history = []
            self._engine = BattleGameEngine(self._map_data)
            self._handle = None
            snapshot = self._build_snapshot_locked(self._engine, self._outputs)
        self._broadcast_from_thread(snapshot)

        thread = threading.Thread(
            target=self._run_battle,
            kwargs={"run_id": run_id, "start_paused": start_paused, "step_once": step_once},
            name="chaser-battle-session",
            daemon=True,
        )
        thread.start()
        return snapshot

    def _run_battle(self, *, run_id: int, start_paused: bool, step_once: bool) -> None:
        with tempfile.TemporaryDirectory(prefix="chaser-battle-") as temp_dir:
            root = Path(temp_dir)
            script_paths: dict[PlayerSide, Path] = {}
            with self._lock:
                programs = self._required_programs_locked()
            for side in PLAYER_SIDES:
                side_dir = root / side.lower()
                side_dir.mkdir()
                script_path = side_dir / programs[side].name
                script_path.write_text(programs[side].source, encoding="utf-8")
                script_paths[side] = script_path

            try:
                handle = self._runner_service.start(
                    script_paths["COOL"],
                    script_paths["HOT"],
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
                self._engine = handle.capture_engine()
                if step_once or not start_paused:
                    handle.release_start_gate(step_once=step_once)
            self._broadcast_current()

            result = handle.wait()
            self._apply_result(run_id, result)

    def _finish_with_error(self, run_id: int, error: Exception) -> None:
        with self._lock:
            if run_id != self._run_id:
                return
            if self._engine is not None and self._engine.status == "RUNNING":
                self._engine.fail(str(error))
            self._status = "ERROR"
            self._runner_status = error.__class__.__name__
            self._player_statuses = {"COOL": "ERROR", "HOT": "ERROR"}
            self._message = str(error)
            snapshot = self._build_snapshot_locked(self._engine, self._outputs)
        self._broadcast_from_thread(snapshot)

    def _apply_result(self, run_id: int, result: BattleRunnerResult) -> None:
        with self._lock:
            if run_id != self._run_id:
                return
            self._engine = result.engine
            self._handle = None
            self._outputs = result.outputs
            self._history = [_serialize_history(record) for record in result.engine.history]
            self._runner_status = result.status
            self._status = result.engine.status
            self._message = _battle_result_message(result.engine)
            self._player_statuses = _result_player_statuses(result.engine)
            if self._message:
                self._append_system_stdout_locked(
                    f"{self._message} ({result.engine.end_reason or '-'})"
                )
            snapshot = self._build_snapshot_locked(self._engine, self._outputs)
        self._broadcast_from_thread(snapshot)

    def _validate_start_locked(self) -> None:
        if self._map_error:
            raise RuntimeError(self._map_error)
        for side in PLAYER_SIDES:
            program = self._programs[side]
            if program is None:
                raise RuntimeError(f"{side}用Pythonファイルを読み込んでください。")
            if not program.syntax_ok:
                raise RuntimeError(f"{side}用Pythonファイルに構文エラーがあります。")

    def _required_programs_locked(self) -> dict[PlayerSide, BattleProgram]:
        programs: dict[PlayerSide, BattleProgram] = {}
        for side in PLAYER_SIDES:
            program = self._programs[side]
            if program is None:
                raise RuntimeError(f"{side} program is missing")
            programs[side] = program
        return programs

    def _terminate_locked(self) -> None:
        if self._handle is None:
            return
        self._engine = self._handle.capture_engine()
        self._outputs = {
            side: BattleProgramOutput(
                return_code=None,
                stdout=self._handle.stdout(side),
                stderr=self._handle.stderr(side),
            )
            for side in PLAYER_SIDES
        }
        self._history = [_serialize_history(record) for record in self._engine.history]
        self._handle.terminate()
        self._handle = None

    def _reset_game_locked(self, *, clear_logs: bool) -> None:
        self._status = "READY"
        self._runner_status = ""
        self._message = ""
        self._engine = None
        self._player_statuses = {"COOL": "", "HOT": ""}
        if clear_logs:
            self._system_stdout = ""
            self._outputs = _empty_outputs()
            self._history = []

    def _set_system_stdout_locked(self, message: str) -> None:
        self._system_stdout = f"{message}\n"

    def _append_system_stdout_locked(self, message: str) -> None:
        if self._system_stdout and not self._system_stdout.endswith("\n"):
            self._system_stdout += "\n"
        self._system_stdout += f"{message}\n"

    def _snapshot_from_handle_locked(self) -> dict[str, Any]:
        if self._handle is None:
            return self._build_snapshot_locked(self._engine, self._outputs)
        engine = self._handle.capture_engine()
        outputs = {
            side: BattleProgramOutput(
                return_code=None,
                stdout=self._handle.stdout(side),
                stderr=self._handle.stderr(side),
            )
            for side in PLAYER_SIDES
        }
        return self._build_snapshot_locked(engine, outputs)

    def _build_snapshot_locked(
        self,
        engine: BattleGameEngine | None,
        outputs: dict[PlayerSide, BattleProgramOutput],
    ) -> dict[str, Any]:
        snapshot_status = self._status
        runner_status = self._runner_status
        message = self._message
        player_statuses = self._player_statuses
        if (
            engine is not None
            and engine.status != "RUNNING"
            and self._status
            in {
                "RUNNING",
                "PAUSED",
            }
        ):
            snapshot_status = engine.status
            runner_status = "COMPLETED" if engine.status == "COMPLETED" else "ERROR"
            message = _battle_result_message(engine)
            player_statuses = _result_player_statuses(engine)

        players = {
            side: _player_snapshot(
                side,
                self._programs[side],
                player_statuses[side],
                engine,
                outputs[side],
                self._map_data,
            )
            for side in PLAYER_SIDES
        }
        return {
            "mode": "battle",
            "status": snapshot_status,
            "runner_status": runner_status,
            "message": message,
            "battle_ready": self._map_error == ""
            and all(
                program is not None and program.syntax_ok for program in self._programs.values()
            ),
            "turn": engine.completed_turns if engine is not None else 0,
            "completed_turns": engine.completed_turns if engine is not None else 0,
            "remaining_turns": engine.remaining_turns
            if engine is not None
            else (self._map_data.turn_limit or 0),
            "turn_limit": self._map_data.turn_limit,
            "active_side": engine.active_side if engine is not None else "COOL",
            "winner": engine.winner if engine is not None else "NONE",
            "end_reason": engine.end_reason if engine is not None else None,
            "map_name": self._map_data.name,
            "board": _battle_board(self._map_data, engine),
            "players": players,
            "stdout": _combined_output(outputs, "stdout") + self._system_stdout,
            "stderr": _combined_output(outputs, "stderr"),
            "history": [_serialize_history(record) for record in engine.history]
            if engine is not None
            else self._history,
            "highlight": _highlight_for_display(engine),
            "map_json": dump_map_to_json(self._map_data),
        }

    def _sync_handle_state_locked(self) -> None:
        if self._handle is None:
            return
        if self._handle.is_paused() and self._status == "RUNNING":
            self._status = "PAUSED"
            self._runner_status = "PAUSED"
            self._player_statuses = {"COOL": "PAUSED", "HOT": "PAUSED"}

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


def _check_source(source: str, filename: str) -> str:
    try:
        compile(source, filename, "exec")
    except SyntaxError as error:
        location = f"{error.filename}:{error.lineno}:{error.offset}"
        return f"{location}: {error.msg}"
    return ""


def _battle_map_error(map_data: MapData) -> str:
    try:
        validate_battle_map(map_data)
    except BattleMapValidationError as error:
        return str(error)
    return ""


def _validate_side(side: str) -> PlayerSide:
    normalized = side.upper()
    if normalized not in PLAYER_SIDES:
        raise ValueError(f"不正なプレイヤーです: {side}")
    return normalized


def _empty_outputs() -> dict[PlayerSide, BattleProgramOutput]:
    return {
        "COOL": BattleProgramOutput(return_code=None, stdout="", stderr=""),
        "HOT": BattleProgramOutput(return_code=None, stdout="", stderr=""),
    }


def _player_snapshot(
    side: PlayerSide,
    program: BattleProgram | None,
    runner_status: str,
    engine: BattleGameEngine | None,
    output: BattleProgramOutput,
    map_data: MapData,
) -> dict[str, Any]:
    position: Position | None
    if engine is not None:
        player = engine.players[side]
        position = player.position
        items = player.acquired_items
        score = player.score
        last_command = player.last_command or "-"
    else:
        position = map_data.start if side == "COOL" else map_data.opponent_start
        items = 0
        score = 0
        last_command = "-"
    return {
        "program_name": program.name if program is not None else "-",
        "syntax_ok": program.syntax_ok if program is not None else False,
        "runner_status": runner_status,
        "position": _serialize_optional_position(position),
        "items": items,
        "score": score,
        "last_command": last_command,
        "stdout": output.stdout,
        "stderr": output.stderr,
    }


def _battle_board(
    map_data: MapData,
    engine: BattleGameEngine | None,
) -> list[list[CellValue]]:
    if engine is None:
        return [list(row) for row in map_data.grid]
    return [row.copy() for row in engine.board]


def _serialize_history(record: BattleActionRecord) -> dict[str, Any]:
    return {
        "action_count": record.action_count,
        "completed_turns": record.completed_turns,
        "remaining_turns": record.remaining_turns,
        "side": record.side,
        "command": record.command,
        "direction": record.direction,
        "position": _serialize_position(record.position),
        "result": list(record.result) if record.result is not None else None,
        "message": record.message,
    }


def _highlight_for_display(engine: BattleGameEngine | None) -> dict[str, Any] | None:
    if engine is None or not engine.history:
        return None
    record = engine.history[-1]
    if record.command not in {"look", "search"} or record.direction is None:
        return None
    delta = DIRECTIONS[record.direction]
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
                x=record.position.x + delta.x * distance,
                y=record.position.y + delta.y * distance,
            )
            for distance in range(1, 10)
        ]
    return {
        "side": record.side,
        "command": record.command,
        "cells": [
            _serialize_position(cell)
            for cell in cells
            if 0 <= cell.x < engine.map_data.width and 0 <= cell.y < engine.map_data.height
        ],
    }


def _combined_output(
    outputs: dict[PlayerSide, BattleProgramOutput],
    field_name: str,
) -> str:
    combined = ""
    for side in PLAYER_SIDES:
        text = cast(str, getattr(outputs[side], field_name))
        for line in text.splitlines(keepends=True):
            combined += f"[{side}] {line}"
        if text and not text.endswith(("\n", "\r")):
            combined += "\n"
    return combined


def _result_player_statuses(engine: BattleGameEngine) -> dict[PlayerSide, str]:
    if engine.status == "ERROR":
        return {"COOL": "ERROR", "HOT": "ERROR"}
    if engine.end_reason == "CLIENT_ERROR" and engine.winner in {"COOL", "HOT"}:
        loser: PlayerSide = "HOT" if engine.winner == "COOL" else "COOL"
        return {
            "COOL": "CLIENT_ERROR" if loser == "COOL" else "COMPLETED",
            "HOT": "CLIENT_ERROR" if loser == "HOT" else "COMPLETED",
        }
    return {"COOL": "COMPLETED", "HOT": "COMPLETED"}


def _battle_result_message(engine: BattleGameEngine) -> str:
    messages: dict[BattleWinner, str] = {
        "NONE": "",
        "COOL": "COOL 勝利",
        "HOT": "HOT 勝利",
        "DRAW": "引き分け",
    }
    return messages[engine.winner]


def _serialize_position(position: Position) -> dict[str, int]:
    return {"x": position.x, "y": position.y}


def _serialize_optional_position(position: Position | None) -> dict[str, int] | None:
    if position is None:
        return None
    return _serialize_position(position)
