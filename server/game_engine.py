from dataclasses import dataclass, field
from typing import Literal

from server.map_service import create_runtime_grid
from server.models import (
    BLOCK,
    FLOOR,
    ITEM,
    MAP_HEIGHT,
    MAP_WIDTH,
    START,
    CellValue,
    MapData,
    MutableGrid,
    Position,
)

Direction = Literal["up", "right", "down", "left"]
GameStatus = Literal["RUNNING", "COMPLETED", "SELF_DESTRUCTED", "ERROR"]

ITEM_SCORE = 3
LOOK_CENTER_DISTANCE = 2
DIRECTIONS: dict[Direction, Position] = {
    "up": Position(x=0, y=-1),
    "right": Position(x=1, y=0),
    "down": Position(x=0, y=1),
    "left": Position(x=-1, y=0),
}


class GameEngineError(RuntimeError):
    pass


class APISequenceError(GameEngineError):
    pass


class InvalidDirectionError(GameEngineError):
    pass


class GameStoppedError(GameEngineError):
    pass


@dataclass(frozen=True)
class ActionRecord:
    turn: int
    command: str
    position: Position
    direction: Direction | None = None
    result: tuple[CellValue, ...] | None = None
    message: str = ""


@dataclass
class GameEngine:
    map_data: MapData
    item_score: int = ITEM_SCORE
    relaxed_sequence: bool = False
    board: MutableGrid = field(init=False)
    position: Position = field(init=False)
    turn: int = field(default=0, init=False)
    acquired_items: int = field(default=0, init=False)
    total_items: int = field(default=0, init=False)
    status: GameStatus = field(default="RUNNING", init=False)
    last_command: str | None = field(default=None, init=False)
    ready_for_action: bool = field(default=False, init=False)
    history: list[ActionRecord] = field(default_factory=list, init=False)
    warnings: list[str] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        self.board = create_runtime_grid(self.map_data)
        self.position = self.map_data.start
        self.board[self.position.y][self.position.x] = FLOOR
        self.total_items = sum(row.count(ITEM) for row in self.board)

    @property
    def score(self) -> int:
        return self.acquired_items * self.item_score

    def get_ready(self) -> list[CellValue]:
        self._ensure_running()
        values = self.current_view()
        self.ready_for_action = True
        self.last_command = "get_ready"
        self._append_history("get_ready", result=values)
        return values

    def current_view(self) -> list[CellValue]:
        values = self._scan_square(self.position)
        values[4] = START
        return values

    def walk(self, direction: str) -> None:
        direction = self._validate_direction(direction)
        self._start_action("walk", direction)
        target = self._move(self.position, direction)

        if not self._is_inside(target):
            self._self_destruct("OUT_OF_BOUNDS", direction=direction)
            return

        target_value = self._cell_at(target)
        if target_value == BLOCK:
            self._self_destruct("BLOCK collision", direction=direction)
            return

        previous_position = self.position
        self.position = target
        if target_value == ITEM:
            self.board[target.y][target.x] = FLOOR
            self.board[previous_position.y][previous_position.x] = BLOCK
            self.acquired_items += 1
            message = "item acquired"
        else:
            message = "moved"

        self._finish_action("walk", direction, message=message)

    def look(self, direction: str) -> list[CellValue]:
        direction = self._validate_direction(direction)
        self._start_action("look", direction)
        center = self._move(self.position, direction, LOOK_CENTER_DISTANCE)
        values = self._scan_square(center)
        self._finish_action("look", direction, result=values)
        return values

    def search(self, direction: str) -> list[CellValue]:
        direction = self._validate_direction(direction)
        self._start_action("search", direction)
        values = [
            self._cell_for_view(self._move(self.position, direction, step)) for step in range(1, 10)
        ]
        self._finish_action("search", direction, result=values)
        return values

    def put(self, direction: str) -> None:
        direction = self._validate_direction(direction)
        self._start_action("put", direction)
        target = self._move(self.position, direction)

        if not self._is_inside(target):
            self._self_destruct("OUT_OF_BOUNDS", direction=direction)
            return

        target_value = self._cell_at(target)
        if target_value == BLOCK:
            message = "block already exists"
            self.warnings.append(message)
        else:
            self.board[target.y][target.x] = BLOCK
            message = "block placed"

        self._finish_action("put", direction, message=message)

    def _start_action(self, command: str, direction: Direction) -> None:
        self._ensure_running()
        if not self.ready_for_action:
            if self.relaxed_sequence:
                self.get_ready()
            else:
                raise APISequenceError("行動前に get_ready() を呼び出してください。")
        self.ready_for_action = False
        self.turn += 1
        self.last_command = f"{command}_{direction}"

    def _finish_action(
        self,
        command: str,
        direction: Direction,
        result: list[CellValue] | None = None,
        message: str = "",
    ) -> None:
        if self._is_surrounded():
            self.status = "SELF_DESTRUCTED"
            message = "SURROUNDED" if message == "" else f"{message} | SURROUNDED"
        elif self.total_items > 0 and self.acquired_items >= self.total_items:
            self.status = "COMPLETED"
            message = "all items acquired" if message == "" else f"{message} | all items acquired"
        self._append_history(command, direction=direction, result=result, message=message)

    def _self_destruct(self, message: str, direction: Direction) -> None:
        self.status = "SELF_DESTRUCTED"
        self._append_history(self.last_command_name, direction=direction, message=message)

    @property
    def last_command_name(self) -> str:
        if self.last_command is None:
            return "-"
        return self.last_command.split("_", maxsplit=1)[0]

    def _ensure_running(self) -> None:
        if self.status != "RUNNING":
            raise GameStoppedError("ゲームは停止しています。")

    def _append_history(
        self,
        command: str,
        direction: Direction | None = None,
        result: list[CellValue] | None = None,
        message: str = "",
    ) -> None:
        self.history.append(
            ActionRecord(
                turn=self.turn,
                command=command,
                direction=direction,
                position=self.position,
                result=tuple(result) if result is not None else None,
                message=message,
            )
        )

    def _validate_direction(self, direction: str) -> Direction:
        if direction not in DIRECTIONS:
            raise InvalidDirectionError(f"不正な方向です: {direction}")
        return direction

    def _move(self, position: Position, direction: Direction, step: int = 1) -> Position:
        delta = DIRECTIONS[direction]
        return Position(x=position.x + delta.x * step, y=position.y + delta.y * step)

    def _scan_square(self, center: Position) -> list[CellValue]:
        return [
            self._cell_for_view(Position(x=center.x + dx, y=center.y + dy))
            for dy in (-1, 0, 1)
            for dx in (-1, 0, 1)
        ]

    def _cell_for_view(self, position: Position) -> CellValue:
        if position == self.position:
            return START
        if not self._is_inside(position):
            return BLOCK
        return self._cell_at(position)

    def _cell_at(self, position: Position) -> CellValue:
        return self.board[position.y][position.x]

    def _is_inside(self, position: Position) -> bool:
        return 0 <= position.x < MAP_WIDTH and 0 <= position.y < MAP_HEIGHT

    def _is_surrounded(self) -> bool:
        return all(
            self._cell_for_view(self._move(self.position, direction)) == BLOCK
            for direction in DIRECTIONS
        )
