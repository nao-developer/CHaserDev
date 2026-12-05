import os
import secrets
import socket
import subprocess
import sys
import threading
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
from server.game_engine import (
    GameEngine,
    GameEngineError,
)
from server.models import MapData
from server.paths import PROJECT_ROOT

RUNNER_HOST = "127.0.0.1"


@dataclass(frozen=True)
class SyntaxCheckResult:
    ok: bool
    error: str = ""


@dataclass
class RunnerResult:
    status: str
    return_code: int | None
    stdout: str
    stderr: str
    engine: GameEngine
    message: str = ""


@dataclass
class RunnerConfig:
    max_turns: int = 100
    timeout_seconds: float = 5.0
    api_timeout_seconds: float = 3600.0


@dataclass
class _RunnerServer:
    engine: GameEngine
    token: str
    max_turns: int
    api_timeout_seconds: float
    host: str = RUNNER_HOST
    on_update: Callable[[], None] | None = None
    _socket: socket.socket = field(init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _stop_event: threading.Event = field(default_factory=threading.Event, init=False)
    _control_condition: threading.Condition = field(
        default_factory=threading.Condition,
        init=False,
    )
    _pause_requested: bool = field(default=False, init=False)
    _step_permits: int = field(default=0, init=False)
    api_error_type: str | None = field(default=None, init=False)
    api_error_message: str = field(default="", init=False)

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
            raise RuntimeError("Runner socket did not return an integer port.")
        return port

    def start(self) -> None:
        self._thread = threading.Thread(target=self._serve, name="chaser-runner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        with self._control_condition:
            self._pause_requested = False
            self._control_condition.notify_all()
        self._socket.close()
        if self._thread is not None:
            self._thread.join(timeout=1)

    def pause(self) -> None:
        with self._control_condition:
            self._pause_requested = True

    def resume(self) -> None:
        with self._control_condition:
            self._pause_requested = False
            self._step_permits = 0
            self._control_condition.notify_all()

    def step(self) -> None:
        with self._control_condition:
            self._pause_requested = True
            self._step_permits += 1
            self._control_condition.notify_all()

    def is_paused(self) -> bool:
        with self._control_condition:
            return self._pause_requested

    def release_start_gate(self, *, step_once: bool) -> bool:
        with self._control_condition:
            if step_once:
                self._pause_requested = True
                self._step_permits += 1
            else:
                self._pause_requested = False
                self._step_permits = 0
            self._control_condition.notify_all()
            return True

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
                request = parse_socket_request(line.decode("utf-8"), expected_token=self.token)
                response = self._dispatch(request)
                stream.write(response.to_json().encode("utf-8") + b"\n")
                stream.flush()
        except Exception as error:
            try:
                connection.sendall(_json_error_line(error))
            except OSError:
                return

    def _dispatch(self, request: ProtocolRequest) -> ProtocolResponse:
        self._wait_for_execution_permit()
        if request.command != "get_ready" and self.engine.turn >= self.max_turns:
            self.api_error_type = "MaxTurnExceededError"
            self.api_error_message = "最大ターン数に到達しました。"
            return ProtocolResponse(
                values=tuple(self.engine.current_view()),
                error_type=self.api_error_type,
                error_message=self.api_error_message,
                turn=self.engine.turn,
                score=self.engine.score,
                status=self.engine.status,
            )

        try:
            values = self._dispatch_to_engine(request)
        except (GameEngineError, ChaserProtocolError) as error:
            self.api_error_type = error.__class__.__name__
            self.api_error_message = str(error)
            return ProtocolResponse(error_type=error.__class__.__name__, error_message=str(error))
        finally:
            self._after_request()
        return ProtocolResponse(
            values=tuple(values),
            turn=self.engine.turn,
            score=self.engine.score,
            status=self.engine.status,
        )

    def _dispatch_to_engine(self, request: ProtocolRequest) -> list[int]:
        if request.command == "get_ready":
            return list(self.engine.get_ready())
        if request.direction is None:
            raise ChaserProtocolError("Action request requires direction.")
        if request.command == "walk":
            self.engine.walk(request.direction)
            return list(self.engine.current_view())
        if request.command == "look":
            return list(self.engine.look(request.direction))
        if request.command == "search":
            return list(self.engine.search(request.direction))
        if request.command == "put":
            self.engine.put(request.direction)
            return list(self.engine.current_view())
        raise ChaserProtocolError("Unsupported command.")

    def _wait_for_execution_permit(self) -> None:
        with self._control_condition:
            while (
                self._pause_requested and self._step_permits == 0 and not self._stop_event.is_set()
            ):
                self._control_condition.wait(timeout=0.1)
            if self._step_permits > 0:
                self._step_permits -= 1

    def _after_request(self) -> None:
        if self.on_update is not None:
            self.on_update()
        with self._control_condition:
            if self._pause_requested:
                self._control_condition.notify_all()


class RunnerHandle:
    def __init__(
        self,
        process: subprocess.Popen[str],
        server: _RunnerServer,
        engine: GameEngine,
        stdout_lines: list[str],
        stderr_lines: list[str],
        stdout_thread: threading.Thread,
        stderr_thread: threading.Thread,
    ) -> None:
        self._process = process
        self._server = server
        self._engine = engine
        self._stdout_lines = stdout_lines
        self._stderr_lines = stderr_lines
        self._stdout_thread = stdout_thread
        self._stderr_thread = stderr_thread
        self._forced_status: str | None = None
        self._forced_message = ""

    @property
    def process_id(self) -> int:
        return self._process.pid

    @property
    def engine(self) -> GameEngine:
        return self._engine

    @property
    def stdout(self) -> str:
        return "".join(self._stdout_lines)

    @property
    def stderr(self) -> str:
        return "".join(self._stderr_lines)

    def is_running(self) -> bool:
        return self._process.poll() is None

    def pause(self) -> None:
        self._server.pause()

    def resume(self) -> None:
        self._server.resume()

    def step(self) -> None:
        self._server.step()

    def is_paused(self) -> bool:
        return self._server.is_paused()

    def release_start_gate(self, *, step_once: bool) -> bool:
        return self._server.release_start_gate(step_once=step_once)

    def wait(self, timeout_seconds: float | None = None) -> RunnerResult:
        try:
            return_code = self._process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            self.terminate(status="TIMEOUT", message="実行がタイムアウトしました。")
            return_code = self._process.wait(timeout=1)

        self._cleanup_threads()
        self._server.stop()
        status = self._forced_status or _status_from_result(
            return_code=return_code,
            engine=self._engine,
            server=self._server,
        )
        message = self._forced_message or self._server.api_error_message
        if status == "RUNTIME_ERROR" and message == "":
            message = "子プロセスが例外終了しました。"
        return RunnerResult(
            status=status,
            return_code=return_code,
            stdout="".join(self._stdout_lines),
            stderr="".join(self._stderr_lines),
            engine=self._engine,
            message=message,
        )

    def terminate(
        self,
        status: str = "TERMINATED",
        message: str = "子プロセスを強制終了しました。",
    ) -> None:
        self._forced_status = status
        self._forced_message = message
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=1)

    def _cleanup_threads(self) -> None:
        self._stdout_thread.join(timeout=1)
        self._stderr_thread.join(timeout=1)


class RunnerService:
    def __init__(self, config: RunnerConfig | None = None) -> None:
        self._config = config or RunnerConfig()

    @property
    def max_turns(self) -> int:
        return self._config.max_turns

    def check_syntax(self, script_path: Path) -> SyntaxCheckResult:
        try:
            source = script_path.read_text(encoding="utf-8")
            compile(source, str(script_path), "exec")
        except SyntaxError as error:
            return SyntaxCheckResult(ok=False, error=_format_syntax_error(error))
        return SyntaxCheckResult(ok=True)

    def run(self, script_path: Path, map_data: MapData) -> RunnerResult:
        syntax = self.check_syntax(script_path)
        engine = GameEngine(map_data)
        if not syntax.ok:
            return RunnerResult(
                status="SYNTAX_ERROR",
                return_code=None,
                stdout="",
                stderr=syntax.error,
                engine=engine,
                message=syntax.error,
            )

        handle = self.start(script_path, map_data)
        return handle.wait(timeout_seconds=self._config.timeout_seconds)

    def start(
        self,
        script_path: Path,
        map_data: MapData,
        *,
        start_paused: bool = False,
        on_update: Callable[[], None] | None = None,
    ) -> RunnerHandle:
        syntax = self.check_syntax(script_path)
        if not syntax.ok:
            raise ValueError(syntax.error)

        engine = GameEngine(map_data)
        token = secrets.token_urlsafe(24)
        server = _RunnerServer(
            engine=engine,
            token=token,
            max_turns=self._config.max_turns,
            api_timeout_seconds=self._config.api_timeout_seconds,
            on_update=on_update,
        )
        if start_paused:
            server.pause()
        server.start()

        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        process = subprocess.Popen(
            [sys.executable, str(script_path)],
            cwd=script_path.parent,
            env=self._build_child_environment(server, token),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        stdout_thread = _start_reader_thread(process.stdout, stdout_lines)
        stderr_thread = _start_reader_thread(process.stderr, stderr_lines)
        return RunnerHandle(
            process=process,
            server=server,
            engine=engine,
            stdout_lines=stdout_lines,
            stderr_lines=stderr_lines,
            stdout_thread=stdout_thread,
            stderr_thread=stderr_thread,
        )

    def _build_child_environment(self, server: _RunnerServer, token: str) -> dict[str, str]:
        env = os.environ.copy()
        existing_pythonpath = env.get("PYTHONPATH")
        pythonpath_parts = [str(PROJECT_ROOT)]
        if existing_pythonpath:
            pythonpath_parts.append(existing_pythonpath)
        env["PYTHONPATH"] = os.pathsep.join(pythonpath_parts)
        env[ENV_HOST] = RUNNER_HOST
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


def _status_from_result(return_code: int, engine: GameEngine, server: _RunnerServer) -> str:
    if server.api_error_type == "MaxTurnExceededError":
        return "MAX_TURNS"
    if server.api_error_type is not None:
        return "API_ERROR"
    if engine.status == "COMPLETED":
        return "COMPLETED"
    if engine.status == "SELF_DESTRUCTED":
        return "SELF_DESTRUCTED"
    if return_code == 0:
        return "COMPLETED"
    return "RUNTIME_ERROR"


def _format_syntax_error(error: SyntaxError) -> str:
    location = f"{error.filename}:{error.lineno}:{error.offset}"
    return f"{location}: {error.msg}"


def _json_error_line(error: Exception) -> bytes:
    response_json = ProtocolResponse.from_dict(protocol_error_response(error)).to_json()
    return (response_json + "\n").encode("utf-8")
