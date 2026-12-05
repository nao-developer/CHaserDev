from typing import Protocol, cast

from chaser.exceptions import (
    ChaserAPIError,
    ChaserProtocolError,
    ChaserTransportError,
    InvalidDirectionError,
)
from chaser.protocol import (
    Direction,
    ProtocolRequest,
    ProtocolResponse,
    build_request,
)
from chaser.socket_transport import SocketTransport


class Transport(Protocol):
    def send(self, request: ProtocolRequest) -> ProtocolResponse: ...


class _MissingTransport:
    def send(self, request: ProtocolRequest) -> ProtocolResponse:
        raise ChaserTransportError(
            "CHaser runner is not connected. "
            "Run this code from CHaser Dev or configure a test transport."
        )


_default_transport: Transport | None = None
_default_client: "Client | None" = None


class Client:
    def __init__(self, transport: Transport | None = None) -> None:
        self._transport = transport if transport is not None else _get_configured_transport()
        self._is_connected = not isinstance(self._transport, _MissingTransport)
        self._stop_on_terminal_error = False

    @property
    def is_connected(self) -> bool:
        return self._is_connected

    def get_ready(self) -> list[int]:
        return self._send(build_request("get_ready"))

    def walk(self, direction: str) -> list[int]:
        return self._send(build_request("walk", _validate_direction(direction)))

    def walk_up(self) -> list[int]:
        return self.walk("up")

    def walk_right(self) -> list[int]:
        return self.walk("right")

    def walk_down(self) -> list[int]:
        return self.walk("down")

    def walk_left(self) -> list[int]:
        return self.walk("left")

    def look(self, direction: str) -> list[int]:
        return self._send(build_request("look", _validate_direction(direction)))

    def look_up(self) -> list[int]:
        return self.look("up")

    def look_right(self) -> list[int]:
        return self.look("right")

    def look_down(self) -> list[int]:
        return self.look("down")

    def look_left(self) -> list[int]:
        return self.look("left")

    def search(self, direction: str) -> list[int]:
        return self._send(build_request("search", _validate_direction(direction)))

    def search_up(self) -> list[int]:
        return self.search("up")

    def search_right(self) -> list[int]:
        return self.search("right")

    def search_down(self) -> list[int]:
        return self.search("down")

    def search_left(self) -> list[int]:
        return self.search("left")

    def put(self, direction: str) -> list[int]:
        return self._send(build_request("put", _validate_direction(direction)))

    def put_up(self) -> list[int]:
        return self.put("up")

    def put_right(self) -> list[int]:
        return self.put("right")

    def put_down(self) -> list[int]:
        return self.put("down")

    def put_left(self) -> list[int]:
        return self.put("left")

    def _send(self, request: ProtocolRequest) -> list[int]:
        if not self._is_connected:
            raise ChaserTransportError("CHaser runner is not connected.")

        try:
            response = self._transport.send(request)
        except (ChaserProtocolError, ChaserTransportError):
            self._is_connected = False
            raise
        if response.is_error:
            self._is_connected = False
            if self._stop_on_terminal_error and response.error_type == "MaxTurnExceededError":
                return list(response.values)
            raise ChaserAPIError(
                response.error_type or "ChaserAPIError",
                response.error_message or "CHaser API error.",
            )
        if response.status is not None and response.status != "RUNNING":
            self._is_connected = False
        return list(response.values)


class Chaser(Client):
    def __init__(self, transport: Transport | None = None) -> None:
        super().__init__(transport=transport)
        self._stop_on_terminal_error = True


def configure_default_transport(transport: Transport) -> None:
    global _default_client, _default_transport
    _default_transport = transport
    _default_client = None


def set_default_client(client: Client) -> None:
    global _default_client
    _default_client = client


def get_default_client() -> Client:
    global _default_client
    if _default_client is None:
        _default_client = Client()
    return _default_client


def reset_default_client() -> None:
    global _default_client, _default_transport
    _default_client = None
    _default_transport = None


def get_ready() -> list[int]:
    return get_default_client().get_ready()


def walk(direction: str) -> list[int]:
    return get_default_client().walk(direction)


def walk_up() -> list[int]:
    return get_default_client().walk_up()


def walk_right() -> list[int]:
    return get_default_client().walk_right()


def walk_down() -> list[int]:
    return get_default_client().walk_down()


def walk_left() -> list[int]:
    return get_default_client().walk_left()


def look(direction: str) -> list[int]:
    return get_default_client().look(direction)


def look_up() -> list[int]:
    return get_default_client().look_up()


def look_right() -> list[int]:
    return get_default_client().look_right()


def look_down() -> list[int]:
    return get_default_client().look_down()


def look_left() -> list[int]:
    return get_default_client().look_left()


def search(direction: str) -> list[int]:
    return get_default_client().search(direction)


def search_up() -> list[int]:
    return get_default_client().search_up()


def search_right() -> list[int]:
    return get_default_client().search_right()


def search_down() -> list[int]:
    return get_default_client().search_down()


def search_left() -> list[int]:
    return get_default_client().search_left()


def put(direction: str) -> list[int]:
    return get_default_client().put(direction)


def put_up() -> list[int]:
    return get_default_client().put_up()


def put_right() -> list[int]:
    return get_default_client().put_right()


def put_down() -> list[int]:
    return get_default_client().put_down()


def put_left() -> list[int]:
    return get_default_client().put_left()


def _get_configured_transport() -> Transport:
    if _default_transport is None:
        environment_transport = SocketTransport.from_environment()
        if environment_transport is not None:
            return environment_transport
        return _MissingTransport()
    return _default_transport


def _validate_direction(direction: str) -> Direction:
    if direction not in {"up", "right", "down", "left"}:
        raise InvalidDirectionError(f"不正な方向です: {direction}")
    return cast(Direction, direction)
