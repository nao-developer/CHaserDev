import copy
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from chaser.exceptions import ChaserProtocolError
from chaser.protocol import ProtocolRequest, ProtocolResponse
from chaser.socket_transport import (
    ENV_HOST,
    ENV_PORT,
    ENV_TIMEOUT,
    ENV_TOKEN,
    parse_socket_request,
    protocol_error_response,
)
from server.battle_engine import (
    BattleGameEngine,
    PlayerSide,
)
from server.game_engine import GameEngineError
from server.models import CellValue, MapData
from server.paths import PROJECT_ROOT
from server.runner_service import RunnerConfig, SyntaxCheckResult

BATTLE_RUNNER_HOST = "127.0.0.1"
PLAYER_SIDES: tuple[PlayerSide, PlayerSide] = ("COOL", "HOT")


@dataclass(frozen=True)
class BattleProgramOutput:
    return_code: int | None
    stdout: str
    stderr: str


@dataclass(frozen=True)
class BattleRunnerResult:
    status: str
    engine: BattleGameEngine
    outputs: dict[PlayerSide, BattleProgramOutput]
    message: str = ""


@dataclass
class _BattleCoordinator:
    engine: BattleGameEngine
    on_update: Callable[[], None] | None = None
    _condition: threading.Condition = field(default_factory=threading.Condition, init=False)
    _paused: bool = field(default=False, init=False)
    _step_permits: int = field(default=0, init=False)
    _step_side: PlayerSide | None = field(default=None, init=False)
    _stopped: bool = field(default=False, init=False)
    _last_activity: float = field(default_factory=time.monotonic, init=False)

    def dispatch(self, side: PlayerSide, request: ProtocolRequest) -> ProtocolResponse:
        with self._condition:
            if not self._wait_until_dispatchable(side):
                return ProtocolResponse(
                    values=tuple(self.engine.current_view(side)),
                    status=self.engine.status,
                )

            try:
                values = self._dispatch_to_engine(side, request)
            except GameEngineError as error:
                self.engine.invalid_command(side, str(error))
                values = self.engine.current_view(side)
            except Exception as error:
                self.engine.fail(str(error))
                values = self.engine.current_view(side)

            if request.command != "get_ready":
                self._step_side = None
            self._last_activity = time.monotonic()
            response = self._response(side, values)
            self._condition.notify_all()

        self._notify_update()
        return response

    def protocol_failed(self, side: PlayerSide, error: Exception) -> ProtocolResponse:
        with self._condition:
            if self.engine.status == "RUNNING":
                if side == self.engine.active_side:
                    self.engine.invalid_command(side, str(error))
                else:
                    self.engine.client_failed(side, str(error))
            self._last_activity = time.monotonic()
            response = ProtocolResponse(
                values=tuple(self.engine.current_view(side)),
                status=self.engine.status,
                error_type=error.__class__.__name__,
                error_message=str(error),
            )
            self._condition.notify_all()

        self._notify_update()
        return response

    def client_failed(self, side: PlayerSide, message: str) -> None:
        with self._condition:
            if self.engine.status != "RUNNING":
                return
            self.engine.client_failed(side, message)
            self._last_activity = time.monotonic()
            self._condition.notify_all()
        self._notify_update()

    def pause(self) -> None:
        with self._condition:
            self._paused = True

    def resume(self) -> None:
        with self._condition:
            self._paused = False
            self._step_permits = 0
            self._step_side = None
            self._last_activity = time.monotonic()
            self._condition.notify_all()

    def step(self) -> None:
        with self._condition:
            self._paused = True
            self._step_permits += 1
            self._last_activity = time.monotonic()
            self._condition.notify_all()

    def stop(self) -> None:
        with self._condition:
            self._stopped = True
            self._paused = False
            self._condition.notify_all()

    def capture_engine(self) -> BattleGameEngine:
        with self._condition:
            return copy.deepcopy(self.engine)

    def release_start_gate(self, *, step_once: bool) -> bool:
        with self._condition:
            if step_once:
                self._paused = True
                self._step_permits += 1
            else:
                self._paused = False
                self._step_permits = 0
                self._step_side = None
            self._last_activity = time.monotonic()
            self._condition.notify_all()
            return True

    def is_paused(self) -> bool:
        with self._condition:
            return self._paused

    def inactive_seconds(self) -> float:
        with self._condition:
            return time.monotonic() - self._last_activity

    def _wait_until_dispatchable(self, side: PlayerSide) -> bool:
        while not self._stopped and self.engine.status == "RUNNING":
            if side != self.engine.active_side:
                self._condition.wait(timeout=0.1)
                continue
            if not self._paused or self._step_side == side:
                return True
            if self._step_permits > 0:
                self._step_permits -= 1
                self._step_side = side
                return True
            self._condition.wait(timeout=0.1)
        return False

    def _dispatch_to_engine(
        self,
        side: PlayerSide,
        request: ProtocolRequest,
    ) -> list[CellValue]:
        if request.command == "get_ready":
            return list(self.engine.get_ready(side))
        if request.direction is None:
            raise ChaserProtocolError("Action request requires direction.")
        if request.command == "walk":
            return list(self.engine.walk(side, request.direction))
        if request.command == "look":
            return list(self.engine.look(side, request.direction))
        if request.command == "search":
            return list(self.engine.search(side, request.direction))
        if request.command == "put":
            return list(self.engine.put(side, request.direction))
        raise ChaserProtocolError("Unsupported command.")

    def _response(self, side: PlayerSide, values: list[CellValue]) -> ProtocolResponse:
        player = self.engine.players[side]
        return ProtocolResponse(
            values=tuple(values),
            turn=self.engine.completed_turns,
            score=player.score,
            status=self.engine.status,
        )

    def _notify_update(self) -> None:
        if self.on_update is not None:
            self.on_update()


@dataclass
class _BattleEndpointServer:
    side: PlayerSide
    coordinator: _BattleCoordinator
    token: str
    api_timeout_seconds: float
    host: str = BATTLE_RUNNER_HOST
    _socket: socket.socket = field(init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _stop_event: threading.Event = field(default_factory=threading.Event, init=False)

    def __post_init__(self) -> None:
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._socket.bind((self.host, 0))
        self._socket.listen()
        self._socket.settimeout(0.1)

    @property
    def port(self) -> int:
        port = self._socket.getsockname()[1]
        if not isinstance(port, int):
            raise RuntimeError("Battle runner socket did not return an integer port.")
        return port

    def start(self) -> None:
        self._thread = threading.Thread(
            target=self._serve,
            name=f"chaser-battle-{self.side.lower()}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._socket.close()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def _serve(self) -> None:
        while not self._stop_event.is_set():
            try:
                connection, _address = self._socket.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with connection:
                connection.settimeout(self.api_timeout_seconds)
                self._handle_connection(connection)

    def _handle_connection(self, connection: socket.socket) -> None:
        try:
            with connection.makefile("rwb") as stream:
                line = stream.readline()
                if not line:
                    return
                try:
                    request = parse_socket_request(
                        line.decode("utf-8"),
                        expected_token=self.token,
                    )
                    response = self.coordinator.dispatch(self.side, request)
                except ChaserProtocolError as error:
                    response = self.coordinator.protocol_failed(self.side, error)
                stream.write(response.to_json().encode("utf-8") + b"\n")
                stream.flush()
        except Exception as error:
            try:
                connection.sendall(_json_error_line(error))
            except OSError:
                return


class BattleRunnerHandle:
    def __init__(
        self,
        *,
        coordinator: _BattleCoordinator,
        processes: dict[PlayerSide, subprocess.Popen[str]],
        servers: dict[PlayerSide, _BattleEndpointServer],
        stdout_lines: dict[PlayerSide, list[str]],
        stderr_lines: dict[PlayerSide, list[str]],
        reader_threads: list[threading.Thread],
        timeout_seconds: float,
    ) -> None:
        self._coordinator = coordinator
        self._processes = processes
        self._servers = servers
        self._stdout_lines = stdout_lines
        self._stderr_lines = stderr_lines
        self._reader_threads = reader_threads
        self._timeout_seconds = timeout_seconds
        self._forced_status: str | None = None
        self._forced_message = ""
        self._cleaned = False

    @property
    def engine(self) -> BattleGameEngine:
        return self._coordinator.engine

    def capture_engine(self) -> BattleGameEngine:
        return self._coordinator.capture_engine()

    def stdout(self, side: PlayerSide) -> str:
        return "".join(self._stdout_lines[side])

    def stderr(self, side: PlayerSide) -> str:
        return "".join(self._stderr_lines[side])

    def process_id(self, side: PlayerSide) -> int:
        return self._processes[side].pid

    def is_running(self) -> bool:
        return self.capture_engine().status == "RUNNING" and self._forced_status is None

    def pause(self) -> None:
        self._coordinator.pause()

    def resume(self) -> None:
        self._coordinator.resume()

    def step(self) -> None:
        self._coordinator.step()

    def is_paused(self) -> bool:
        return self._coordinator.is_paused()

    def release_start_gate(self, *, step_once: bool) -> bool:
        return self._coordinator.release_start_gate(step_once=step_once)

    def wait(self) -> BattleRunnerResult:
        while self._forced_status is None:
            engine = self.capture_engine()
            if engine.status != "RUNNING":
                break
            if self._record_exited_process():
                continue
            if (
                not self._coordinator.is_paused()
                and self._coordinator.inactive_seconds() >= self._timeout_seconds
            ):
                self._coordinator.client_failed(
                    engine.active_side,
                    "実行がタイムアウトしました。",
                )
                continue
            time.sleep(0.02)

        status = self._forced_status
        if status is None:
            status = "COMPLETED" if self.capture_engine().status == "COMPLETED" else "ERROR"
        self._stop_processes()
        self._cleanup()
        return BattleRunnerResult(
            status=status,
            engine=self.capture_engine(),
            outputs=self._outputs(),
            message=self._forced_message,
        )

    def terminate(
        self,
        status: str = "TERMINATED",
        message: str = "対戦を終了しました。",
    ) -> None:
        self._forced_status = status
        self._forced_message = message
        self._coordinator.stop()
        self._stop_processes()

    def _record_exited_process(self) -> bool:
        for side in PLAYER_SIDES:
            return_code = self._processes[side].poll()
            if return_code is None:
                continue
            message = (
                "プログラムが終了しました。"
                if return_code == 0
                else f"プログラムが異常終了しました。終了コード: {return_code}"
            )
            self._coordinator.client_failed(side, message)
            return True
        return False

    def _stop_processes(self) -> None:
        self._coordinator.stop()
        for process in self._processes.values():
            if process.poll() is None:
                process.terminate()
        for process in self._processes.values():
            if process.poll() is not None:
                continue
            try:
                process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=1)

    def _cleanup(self) -> None:
        if self._cleaned:
            return
        for thread in self._reader_threads:
            thread.join(timeout=1)
        for server in self._servers.values():
            server.stop()
        self._cleaned = True

    def _outputs(self) -> dict[PlayerSide, BattleProgramOutput]:
        return {
            side: BattleProgramOutput(
                return_code=self._processes[side].poll(),
                stdout=self.stdout(side),
                stderr=self.stderr(side),
            )
            for side in PLAYER_SIDES
        }


class BattleRunnerService:
    def __init__(self, config: RunnerConfig | None = None) -> None:
        self._config = config or RunnerConfig(timeout_seconds=10)

    def check_syntax(self, script_path: Path) -> SyntaxCheckResult:
        try:
            source = script_path.read_text(encoding="utf-8")
            compile(source, str(script_path), "exec")
        except SyntaxError as error:
            location = f"{error.filename}:{error.lineno}:{error.offset}"
            return SyntaxCheckResult(ok=False, error=f"{location}: {error.msg}")
        return SyntaxCheckResult(ok=True)

    def run(
        self,
        cool_script_path: Path,
        hot_script_path: Path,
        map_data: MapData,
    ) -> BattleRunnerResult:
        handle = self.start(cool_script_path, hot_script_path, map_data)
        return handle.wait()

    def start(
        self,
        cool_script_path: Path,
        hot_script_path: Path,
        map_data: MapData,
        *,
        start_paused: bool = False,
        on_update: Callable[[], None] | None = None,
    ) -> BattleRunnerHandle:
        script_paths: dict[PlayerSide, Path] = {
            "COOL": cool_script_path,
            "HOT": hot_script_path,
        }
        for side, script_path in script_paths.items():
            syntax = self.check_syntax(script_path)
            if not syntax.ok:
                raise ValueError(f"{side}: {syntax.error}")

        coordinator = _BattleCoordinator(
            engine=BattleGameEngine(map_data),
            on_update=on_update,
        )
        if start_paused:
            coordinator.pause()

        servers: dict[PlayerSide, _BattleEndpointServer] = {}
        processes: dict[PlayerSide, subprocess.Popen[str]] = {}
        stdout_lines: dict[PlayerSide, list[str]] = {"COOL": [], "HOT": []}
        stderr_lines: dict[PlayerSide, list[str]] = {"COOL": [], "HOT": []}
        reader_threads: list[threading.Thread] = []

        try:
            for side in PLAYER_SIDES:
                token = secrets.token_urlsafe(24)
                server = _BattleEndpointServer(
                    side=side,
                    coordinator=coordinator,
                    token=token,
                    api_timeout_seconds=self._config.api_timeout_seconds,
                )
                server.start()
                servers[side] = server
                process = subprocess.Popen(
                    [sys.executable, str(script_paths[side])],
                    cwd=script_paths[side].parent,
                    env=self._build_child_environment(server, token),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                processes[side] = process
                reader_threads.append(_start_reader_thread(process.stdout, stdout_lines[side]))
                reader_threads.append(_start_reader_thread(process.stderr, stderr_lines[side]))
        except Exception:
            coordinator.stop()
            for process in processes.values():
                if process.poll() is None:
                    process.terminate()
            for server in servers.values():
                server.stop()
            raise

        return BattleRunnerHandle(
            coordinator=coordinator,
            processes=processes,
            servers=servers,
            stdout_lines=stdout_lines,
            stderr_lines=stderr_lines,
            reader_threads=reader_threads,
            timeout_seconds=self._config.timeout_seconds,
        )

    def _build_child_environment(
        self,
        server: _BattleEndpointServer,
        token: str,
    ) -> dict[str, str]:
        env = os.environ.copy()
        existing_pythonpath = env.get("PYTHONPATH")
        pythonpath_parts = [str(PROJECT_ROOT)]
        if existing_pythonpath:
            pythonpath_parts.append(existing_pythonpath)
        env["PYTHONPATH"] = os.pathsep.join(pythonpath_parts)
        env[ENV_HOST] = BATTLE_RUNNER_HOST
        env[ENV_PORT] = str(server.port)
        env[ENV_TOKEN] = token
        env[ENV_TIMEOUT] = str(self._config.api_timeout_seconds)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        return env


def _start_reader_thread(stream: IO[str] | None, output: list[str]) -> threading.Thread:
    def read_stream() -> None:
        if stream is None:
            return
        for line in stream:
            output.append(line)

    thread = threading.Thread(target=read_stream, daemon=True)
    thread.start()
    return thread


def _json_error_line(error: Exception) -> bytes:
    response_json = ProtocolResponse.from_dict(protocol_error_response(error)).to_json()
    return (response_json + "\n").encode("utf-8")
