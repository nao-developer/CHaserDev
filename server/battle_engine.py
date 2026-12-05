from dataclasses import dataclass, field
from typing import Literal, cast

from server.game_engine import (
    DIRECTIONS,
    LOOK_CENTER_DISTANCE,
    APISequenceError,
    Direction,
    GameStoppedError,
    InvalidDirectionError,
)
from server.map_service import create_runtime_grid, validate_battle_map
from server.models import BLOCK, FLOOR, ITEM, CellValue, MapData, MutableGrid, Position

PlayerSide = Literal["COOL", "HOT"]
BattleStatus = Literal["RUNNING", "COMPLETED", "ERROR"]
BattleWinner = Literal["NONE", "COOL", "HOT", "DRAW"]
BattleEndReason = Literal[
    "PUT",
    "SURROUNDED",
    "BLOCK_COLLISION",
    "TURN_LIMIT",
    "ITEMS_EXHAUSTED",
    "INVALID_COMMAND",
    "CLIENT_ERROR",
    "INFRASTRUCTURE_ERROR",
]


class InvalidPlayerSideError(ValueError):
    pass


class NotPlayersTurnError(RuntimeError):
    pass


@dataclass
class BattlePlayerState:
    side: PlayerSide
    position: Position
    acquired_items: int = 0
    ready_for_action: bool = False
    last_command: str | None = None

    @property
    def score(self) -> int:
        return self.acquired_items


@dataclass(frozen=True)
class BattleActionRecord:
    action_count: int
    completed_turns: int
    remaining_turns: int
    side: PlayerSide
    command: str
    position: Position
    direction: Direction | None = None
    result: tuple[CellValue, ...] | None = None
    message: str = ""


@dataclass
class BattleGameEngine:
    map_data: MapData
    board: MutableGrid = field(init=False)
    players: dict[PlayerSide, BattlePlayerState] = field(init=False)
    active_side: PlayerSide = field(default="COOL", init=False)
    action_count: int = field(default=0, init=False)
    completed_turns: int = field(default=0, init=False)
    status: BattleStatus = field(default="RUNNING", init=False)
    winner: BattleWinner = field(default="NONE", init=False)
    end_reason: BattleEndReason | None = field(default=None, init=False)
    history: list[BattleActionRecord] = field(default_factory=list, init=False)

    def __post_init__(self) -> None:
        validate_battle_map(self.map_data)
        hot_start = self.map_data.opponent_start
        if hot_start is None:  # validate_battle_map narrows this only at runtime.
            raise AssertionError("Hot start position is required")

        self.board = create_runtime_grid(self.map_data)
        self.board[self.map_data.start.y][self.map_data.start.x] = FLOOR
        self.players = {
            "COOL": BattlePlayerState(side="COOL", position=self.map_data.start),
            "HOT": BattlePlayerState(side="HOT", position=hot_start),
        }
        if not any(ITEM in row for row in self.board):
            self._resolve_item_counts("ITEMS_EXHAUSTED")

    @property
    def turn_limit(self) -> int:
        if self.map_data.turn_limit is None:
            raise AssertionError("Turn limit is required")
        return self.map_data.turn_limit

    @property
    def remaining_turns(self) -> int:
        return max(self.turn_limit - self.completed_turns, 0)

    def get_ready(self, side: str) -> list[CellValue]:
        player = self._player_for_current_turn(side)
        if player.ready_for_action:
            raise APISequenceError("get_ready() is already completed for this action")

        values = self.current_view(player.side)
        player.ready_for_action = True
        player.last_command = "get_ready"
        self._append_history(player.side, "get_ready", result=values)
        return values

    def current_view(self, side: str) -> list[CellValue]:
        player = self.players[self._validate_side(side)]
        return self._scan_square(player.side, player.position)

    def walk(self, side: str, direction: str) -> list[CellValue]:
        valid_direction = self._validate_direction(direction)
        player = self._start_action(side, "walk", valid_direction)
        previous_position = player.position
        target = self._move(previous_position, valid_direction)
        player.position = target

        message = "moved"
        if self._is_inside(target) and self._cell_at(target) == ITEM:
            self.board[target.y][target.x] = FLOOR
            if self._is_inside(previous_position):
                self.board[previous_position.y][previous_position.x] = BLOCK
            player.acquired_items += 1
            message = "item acquired"

        values = self.current_view(player.side)
        self._finish_action(player.side, "walk", valid_direction, values, message)
        return values

    def look(self, side: str, direction: str) -> list[CellValue]:
        valid_direction = self._validate_direction(direction)
        player = self._start_action(side, "look", valid_direction)
        center = self._move(player.position, valid_direction, LOOK_CENTER_DISTANCE)
        values = self._scan_square(player.side, center)
        self._finish_action(player.side, "look", valid_direction, values)
        return values

    def search(self, side: str, direction: str) -> list[CellValue]:
        valid_direction = self._validate_direction(direction)
        player = self._start_action(side, "search", valid_direction)
        values = [
            self._cell_for_view(
                player.side,
                self._move(player.position, valid_direction, distance),
            )
            for distance in range(1, 10)
        ]
        self._finish_action(player.side, "search", valid_direction, values)
        return values

    def put(self, side: str, direction: str) -> list[CellValue]:
        valid_direction = self._validate_direction(direction)
        player = self._start_action(side, "put", valid_direction)
        target = self._move(player.position, valid_direction)

        if self._is_inside(target):
            self.board[target.y][target.x] = BLOCK

        values = self.current_view(player.side)
        self._finish_action(player.side, "put", valid_direction, values)
        return values

    def invalid_command(self, side: str, message: str = "invalid command") -> None:
        player = self._player_for_current_turn(side)
        player.ready_for_action = False
        player.last_command = "invalid_command"
        self.action_count += 1
        self._complete_hot_turn(player.side)
        self._set_loser(player.side, "INVALID_COMMAND")
        self._append_history(player.side, "invalid_command", message=message)

    def client_failed(self, side: str, message: str = "client disconnected") -> None:
        self._ensure_running()
        valid_side = self._validate_side(side)
        self.players[valid_side].ready_for_action = False
        self.players[valid_side].last_command = "client_error"
        self._set_loser(valid_side, "CLIENT_ERROR")
        self._append_history(valid_side, "client_error", message=message)

    def fail(self, message: str = "battle infrastructure error") -> None:
        self._ensure_running()
        self.status = "ERROR"
        self.winner = "NONE"
        self.end_reason = "INFRASTRUCTURE_ERROR"
        self._append_history(self.active_side, "error", message=message)

    def _start_action(
        self,
        side: str,
        command: str,
        direction: Direction,
    ) -> BattlePlayerState:
        player = self._player_for_current_turn(side)
        if not player.ready_for_action:
            raise APISequenceError("Call get_ready() before an action")

        player.ready_for_action = False
        player.last_command = f"{command}_{direction}"
        self.action_count += 1
        return player

    def _finish_action(
        self,
        side: PlayerSide,
        command: str,
        direction: Direction,
        result: list[CellValue],
        message: str = "",
    ) -> None:
        self._resolve_board_result(side)
        self._complete_hot_turn(side)
        if self.status == "RUNNING":
            if not any(ITEM in row for row in self.board):
                self._resolve_item_counts("ITEMS_EXHAUSTED")
            elif self.remaining_turns == 0:
                self._resolve_item_counts("TURN_LIMIT")

        self._append_history(
            side,
            command,
            direction=direction,
            result=result,
            message=message,
        )
        if self.status == "RUNNING":
            self.active_side = self._opponent(side)

    def _resolve_board_result(self, actor: PlayerSide) -> None:
        for candidate in (self._opponent(actor), actor):
            position = self.players[candidate].position
            if self._physical_cell_for_judge(position) == BLOCK:
                reason: BattleEndReason = "PUT" if candidate != actor else "BLOCK_COLLISION"
                self._set_loser(candidate, reason)
                return
            if self._is_surrounded(position):
                self._set_loser(candidate, "SURROUNDED")
                return

    def _complete_hot_turn(self, side: PlayerSide) -> None:
        if side == "HOT":
            self.completed_turns += 1

    def _resolve_item_counts(self, reason: Literal["TURN_LIMIT", "ITEMS_EXHAUSTED"]) -> None:
        cool_items = self.players["COOL"].acquired_items
        hot_items = self.players["HOT"].acquired_items
        self.status = "COMPLETED"
        self.end_reason = reason
        if cool_items > hot_items:
            self.winner = "COOL"
        elif hot_items > cool_items:
            self.winner = "HOT"
        else:
            self.winner = "DRAW"

    def _set_loser(self, loser: PlayerSide, reason: BattleEndReason) -> None:
        self.status = "COMPLETED"
        self.winner = self._opponent(loser)
        self.end_reason = reason

    def _player_for_current_turn(self, side: str) -> BattlePlayerState:
        self._ensure_running()
        valid_side = self._validate_side(side)
        if valid_side != self.active_side:
            raise NotPlayersTurnError(f"It is {self.active_side}'s turn, not {valid_side}'s turn")
        return self.players[valid_side]

    def _append_history(
        self,
        side: PlayerSide,
        command: str,
        direction: Direction | None = None,
        result: list[CellValue] | None = None,
        message: str = "",
    ) -> None:
        self.history.append(
            BattleActionRecord(
                action_count=self.action_count,
                completed_turns=self.completed_turns,
                remaining_turns=self.remaining_turns,
                side=side,
                command=command,
                direction=direction,
                position=self.players[side].position,
                result=tuple(result) if result is not None else None,
                message=message,
            )
        )

    def _scan_square(self, viewer: PlayerSide, center: Position) -> list[CellValue]:
        return [
            self._cell_for_view(viewer, Position(x=center.x + dx, y=center.y + dy))
            for dy in (-1, 0, 1)
            for dx in (-1, 0, 1)
        ]

    def _cell_for_view(self, viewer: PlayerSide, position: Position) -> CellValue:
        if not self._is_inside(position):
            return BLOCK
        if self.players[self._opponent(viewer)].position == position:
            return 1
        return self._cell_at(position)

    def _physical_cell_for_judge(self, position: Position) -> CellValue:
        if not self._is_inside(position):
            return BLOCK
        return self._cell_at(position)

    def _is_surrounded(self, position: Position) -> bool:
        return all(
            self._physical_cell_for_judge(self._move(position, direction)) == BLOCK
            for direction in DIRECTIONS
        )

    def _cell_at(self, position: Position) -> CellValue:
        return self.board[position.y][position.x]

    def _is_inside(self, position: Position) -> bool:
        return 0 <= position.x < self.map_data.width and 0 <= position.y < self.map_data.height

    @staticmethod
    def _move(position: Position, direction: Direction, distance: int = 1) -> Position:
        delta = DIRECTIONS[direction]
        return Position(
            x=position.x + delta.x * distance,
            y=position.y + delta.y * distance,
        )

    @staticmethod
    def _opponent(side: PlayerSide) -> PlayerSide:
        return "HOT" if side == "COOL" else "COOL"

    @staticmethod
    def _validate_side(side: str) -> PlayerSide:
        if side not in ("COOL", "HOT"):
            raise InvalidPlayerSideError(f"Invalid player side: {side}")
        return cast(PlayerSide, side)

    @staticmethod
    def _validate_direction(direction: str) -> Direction:
        if direction not in DIRECTIONS:
            raise InvalidDirectionError(f"Invalid direction: {direction}")
        return direction

    def _ensure_running(self) -> None:
        if self.status != "RUNNING":
            raise GameStoppedError("The battle is stopped")
