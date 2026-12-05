from dataclasses import dataclass
from typing import Literal

MAP_WIDTH = 15
MAP_HEIGHT = 17

CellValue = Literal[0, 1, 2, 3]
Grid = tuple[tuple[CellValue, ...], ...]
MutableGrid = list[list[CellValue]]

FLOOR: CellValue = 0
START: CellValue = 1
BLOCK: CellValue = 2
ITEM: CellValue = 3


@dataclass(frozen=True)
class Position:
    x: int
    y: int


def point_symmetric_position(position: Position) -> Position:
    return Position(x=MAP_WIDTH - 1 - position.x, y=MAP_HEIGHT - 1 - position.y)


@dataclass(frozen=True)
class MapData:
    name: str
    grid: Grid
    start: Position
    opponent_start: Position | None = None
    turn_limit: int | None = None
    declared_cool_start: Position | None = None
    declared_hot_start: Position | None = None

    @property
    def width(self) -> int:
        return len(self.grid[0]) if self.grid else 0

    @property
    def height(self) -> int:
        return len(self.grid)

    def cell_at(self, position: Position) -> CellValue:
        return self.grid[position.y][position.x]

    def to_mutable_grid(self) -> MutableGrid:
        return [list(row) for row in self.grid]


@dataclass
class MapState:
    default_map: MapData
    active_map: MapData

    @classmethod
    def from_default(cls, default_map: MapData) -> "MapState":
        return cls(default_map=default_map, active_map=default_map)

    def replace_active_map(self, active_map: MapData) -> None:
        self.active_map = active_map

    def set_default_map(self, default_map: MapData) -> None:
        self.default_map = default_map
