import json
import os
import socket
from dataclasses import dataclass
from typing import Any

from chaser.exceptions import ChaserProtocolError, ChaserTransportError
from chaser.protocol import ProtocolRequest, ProtocolResponse

ENV_HOST = "CHASER_RUNNER_HOST"
ENV_PORT = "CHASER_RUNNER_PORT"
ENV_TOKEN = "CHASER_RUNNER_TOKEN"
ENV_TIMEOUT = "CHASER_RUNNER_TIMEOUT"


@dataclass(frozen=True)
class SocketTransportConfig:
    host: str
    port: int
    token: str
    timeout_seconds: float = 5.0


class SocketTransport:
    def __init__(self, config: SocketTransportConfig) -> None:
        self._config = config

    @classmethod
    def from_environment(cls) -> "SocketTransport | None":
        host = os.environ.get(ENV_HOST)
        port_text = os.environ.get(ENV_PORT)
        token = os.environ.get(ENV_TOKEN)
        timeout_text = os.environ.get(ENV_TIMEOUT, "5")
        if host is None or port_text is None or token is None:
            return None
        try:
            port = int(port_text)
            timeout_seconds = float(timeout_text)
        except ValueError as error:
            raise ChaserTransportError("Invalid CHaser runner environment.") from error
        return cls(
            SocketTransportConfig(
                host=host,
                port=port,
                token=token,
                timeout_seconds=timeout_seconds,
            )
        )

    def send(self, request: ProtocolRequest) -> ProtocolResponse:
        payload = json.dumps(
            {"token": self._config.token, "request": request.to_dict()},
            separators=(",", ":"),
        )
        try:
            with socket.create_connection(
                (self._config.host, self._config.port),
                timeout=self._config.timeout_seconds,
            ) as connection:
                connection.settimeout(self._config.timeout_seconds)
                with connection.makefile("rwb") as stream:
                    stream.write(payload.encode("utf-8") + b"\n")
                    stream.flush()
                    response_line = stream.readline()
        except OSError as error:
            raise ChaserTransportError("Failed to communicate with CHaser runner.") from error

        if not response_line:
            raise ChaserTransportError("CHaser runner closed the connection without response.")

        try:
            response_payload = json.loads(response_line.decode("utf-8"))
        except json.JSONDecodeError as error:
            raise ChaserProtocolError("Invalid runner response JSON.") from error
        if not isinstance(response_payload, dict):
            raise ChaserProtocolError("Runner response must be a JSON object.")
        return ProtocolResponse.from_dict(response_payload)


def parse_socket_request(payload: str, expected_token: str) -> ProtocolRequest:
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as error:
        raise ChaserProtocolError("Invalid socket request JSON.") from error
    if not isinstance(data, dict):
        raise ChaserProtocolError("Socket request must be a JSON object.")
    token = data.get("token")
    request = data.get("request")
    if token != expected_token:
        raise ChaserProtocolError("Invalid runner token.")
    if not isinstance(request, dict):
        raise ChaserProtocolError("Socket request is missing request object.")
    return ProtocolRequest.from_dict(request)


def protocol_error_response(error: Exception) -> dict[str, Any]:
    return {
        "error_type": error.__class__.__name__,
        "error_message": str(error),
        "values": [],
    }
