class ChaserError(Exception):
    """Base exception for the chaser client package."""


class InvalidDirectionError(ChaserError, ValueError):
    """Raised when an API method receives an unsupported direction."""


class ChaserProtocolError(ChaserError):
    """Raised when an internal protocol message is malformed."""


class ChaserTransportError(ChaserError):
    """Raised when the client cannot communicate with a runner."""


class ChaserAPIError(ChaserError):
    """Raised when the runner reports a CHaser API error."""

    def __init__(self, error_type: str, message: str) -> None:
        super().__init__(message)
        self.error_type = error_type
        self.message = message
