import json
from dataclasses import dataclass
from typing import Any, Literal, cast

from chaser.exceptions import ChaserProtocolError

Direction = Literal["up", "right", "down", "left"]
Command = Literal["get_ready", "walk", "look", "search", "put"]

VALID_DIRECTIONS: set[str] = {"up", "right", "down", "left"}
VALUE_MIN = 0
VALUE_MAX = 3


@dataclass(frozen=True)
class ProtocolRequest:
    command: Command
    direction: Direction | None = None

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"command": self.command}
        if self.direction is not None:
            data["direction"] = self.direction
        return data

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProtocolRequest":
        command = data.get("command")
        direction = data.get("direction")

        if command == "get_ready":
            if direction is not None:
                raise ChaserProtocolError("get_ready request must not include direction.")
            return cls(command="get_ready")

        if command not in {"walk", "look", "search", "put"}:
            raise ChaserProtocolError("Unsupported command.")
        if direction not in VALID_DIRECTIONS:
            raise ChaserProtocolError("Unsupported direction.")

        return cls(command=cast(Command, command), direction=cast(Direction, direction))

    @classmethod
    def from_json(cls, payload: str) -> "ProtocolRequest":
        data = _decode_json_object(payload)
        return cls.from_dict(data)


@dataclass(frozen=True)
class ProtocolResponse:
    values: tuple[int, ...] = ()
    turn: int | None = None
    score: int | None = None
    status: str | None = None
    error_type: str | None = None
    error_message: str | None = None

    @property
    def is_error(self) -> bool:
        return self.error_type is not None

    def to_dict(self) -> dict[str, object]:
        data: dict[str, object] = {"values": list(self.values)}
        if self.turn is not None:
            data["turn"] = self.turn
        if self.score is not None:
            data["score"] = self.score
        if self.status is not None:
            data["status"] = self.status
        if self.error_type is not None:
            data["error_type"] = self.error_type
        if self.error_message is not None:
            data["error_message"] = self.error_message
        return data

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProtocolResponse":
        values = _parse_values(data.get("values", []))
        turn = _parse_optional_int(data.get("turn"), "turn")
        score = _parse_optional_int(data.get("score"), "score")
        status = _parse_optional_str(data.get("status"), "status")
        error_type = _parse_optional_str(data.get("error_type"), "error_type")
        error_message = _parse_optional_str(data.get("error_message"), "error_message")

        if error_type is None and error_message is not None:
            raise ChaserProtocolError("error_message requires error_type.")
        if error_type is not None and error_message is None:
            raise ChaserProtocolError("error_type requires error_message.")

        return cls(
            values=values,
            turn=turn,
            score=score,
            status=status,
            error_type=error_type,
            error_message=error_message,
        )

    @classmethod
    def from_json(cls, payload: str) -> "ProtocolResponse":
        data = _decode_json_object(payload)
        return cls.from_dict(data)


def build_request(command: str, direction: str | None = None) -> ProtocolRequest:
    return ProtocolRequest.from_dict({"command": command, "direction": direction})


def _decode_json_object(payload: str) -> dict[str, Any]:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as error:
        raise ChaserProtocolError("Invalid JSON payload.") from error
    if not isinstance(data, dict):
        raise ChaserProtocolError("Protocol payload must be a JSON object.")
    return data


def _parse_values(raw_values: object) -> tuple[int, ...]:
    if not isinstance(raw_values, list):
        raise ChaserProtocolError("values must be a list.")

    values: list[int] = []
    for value in raw_values:
        if not isinstance(value, int) or not VALUE_MIN <= value <= VALUE_MAX:
            raise ChaserProtocolError("values must contain integers from 0 to 3.")
        values.append(value)
    return tuple(values)


def _parse_optional_int(value: object, field_name: str) -> int | None:
    if value is None:
        return None
    if not isinstance(value, int):
        raise ChaserProtocolError(f"{field_name} must be an integer.")
    return value


def _parse_optional_str(value: object, field_name: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ChaserProtocolError(f"{field_name} must be a string.")
    return value
