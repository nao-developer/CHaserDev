import json
from pathlib import Path
from typing import Any

from server.models import (
    BLOCK,
    FLOOR,
    ITEM,
    MAP_HEIGHT,
    MAP_WIDTH,
    START,
    CellValue,
    Grid,
    MapData,
    MutableGrid,
    Position,
    point_symmetric_position,
)
from server.paths import DEFAULT_MAP_PATH

PRODUCTION_VALUES_TO_INTERNAL: dict[int, CellValue] = {
    0: FLOOR,
    1: BLOCK,
    2: ITEM,
    3: START,
    4: FLOOR,
}

INTERNAL_VALUES_TO_PRODUCTION: dict[CellValue, int] = {
    FLOOR: 0,
    BLOCK: 1,
    ITEM: 2,
    START: 3,
}


class MapImportError(ValueError):
    def __init__(self, message: str, position: Position | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.position = position

    def __str__(self) -> str:
        if self.position is None:
            return f"MapImportError: {self.message}"
        return f"MapImportError: {self.message} 位置: x={self.position.x}, y={self.position.y}"


class BattleMapValidationError(MapImportError):
    pass


def load_default_map() -> MapData:
    return load_map_from_path(DEFAULT_MAP_PATH)


def load_map_from_path(path: Path) -> MapData:
    return load_map_from_json_text(path.read_text(encoding="utf-8"), name=path.name)


def load_map_from_json_text(map_text: str, name: str = "uploaded.json") -> MapData:
    try:
        raw_data = json.loads(map_text)
    except json.JSONDecodeError as error:
        raise MapImportError(f"JSON の形式が正しくありません: {error.msg}") from error

    if not isinstance(raw_data, dict):
        raise MapImportError("JSON のルートはオブジェクトである必要があります。")

    size_x = raw_data.get("map_size_x")
    size_y = raw_data.get("map_size_y")
    if size_x != MAP_WIDTH or size_y != MAP_HEIGHT:
        raise MapImportError(
            f"map_size_x は{MAP_WIDTH}、map_size_y は{MAP_HEIGHT}である必要があります。"
        )

    map_data = raw_data.get("map_data")
    if not isinstance(map_data, list):
        raise MapImportError("map_data は配列である必要があります。")

    grid, start, opponent_start = _parse_production_rows(map_data)
    return MapData(
        name=name,
        grid=grid,
        start=start,
        opponent_start=opponent_start,
        turn_limit=_optional_positive_int(raw_data.get("turn")),
        declared_cool_start=_optional_metadata_position(raw_data.get("cool")),
        declared_hot_start=_optional_metadata_position(raw_data.get("hot")),
    )


def dump_map_to_json(map_data: MapData) -> str:
    name = Path(map_data.name).stem or "chaser-map"
    hot_position = map_data.opponent_start or point_symmetric_position(map_data.start)
    return (
        json.dumps(
            {
                "name": name,
                "room_id": name,
                "map_size_x": MAP_WIDTH,
                "map_size_y": MAP_HEIGHT,
                "map_data": _production_rows_from_map(map_data),
                "cool": {
                    "status": False,
                    "turn": False,
                    "x": map_data.start.x,
                    "y": map_data.start.y,
                },
                "hot": {
                    "status": False,
                    "turn": False,
                    "x": hot_position.x,
                    "y": hot_position.y,
                },
                "turn": map_data.turn_limit if map_data.turn_limit is not None else 100,
                "cpu": {
                    "level": "2?hotoke=0&item=1&naname=1",
                    "turn": "cool",
                    "advanced_option": {},
                },
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )


def save_map_to_path(map_data: MapData, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_map_to_json(map_data), encoding="utf-8")


def create_runtime_grid(map_data: MapData) -> MutableGrid:
    return map_data.to_mutable_grid()


def validate_battle_map(map_data: MapData) -> None:
    if map_data.opponent_start is None:
        raise BattleMapValidationError("対戦モードでは Hot 開始位置 4 が1つ必要です。")
    if map_data.opponent_start == map_data.start:
        raise BattleMapValidationError("Cool と Hot の開始位置は異なる必要があります。")
    expected_hot = point_symmetric_position(map_data.start)
    if map_data.opponent_start != expected_hot:
        raise BattleMapValidationError(
            "Hot 開始位置は盤面中央を基準に Cool 開始位置と点対称である必要があります。",
            map_data.opponent_start,
        )
    if map_data.turn_limit is None or map_data.turn_limit <= 0:
        raise BattleMapValidationError("対戦モードでは turn に正の整数が必要です。")
    if map_data.declared_cool_start is not None and map_data.declared_cool_start != map_data.start:
        raise BattleMapValidationError(
            "cool の座標は map_data の Cool 開始位置 3 と一致する必要があります。",
            map_data.declared_cool_start,
        )
    if (
        map_data.declared_hot_start is not None
        and map_data.declared_hot_start != map_data.opponent_start
    ):
        raise BattleMapValidationError(
            "hot の座標は map_data の Hot 開始位置 4 と一致する必要があります。",
            map_data.declared_hot_start,
        )


def _parse_production_rows(rows: list[Any]) -> tuple[Grid, Position, Position | None]:
    if len(rows) != MAP_HEIGHT:
        raise MapImportError(f"map_data は{MAP_HEIGHT}行である必要があります。")

    parsed_rows: list[tuple[CellValue, ...]] = []
    start_positions: list[Position] = []
    opponent_positions: list[Position] = []
    for y, row in enumerate(rows):
        if not isinstance(row, list):
            raise MapImportError("map_data の各行は配列である必要があります。", Position(x=0, y=y))
        if len(row) != MAP_WIDTH:
            raise MapImportError(
                f"map_data の各行は{MAP_WIDTH}列である必要があります。",
                Position(x=len(row), y=y),
            )

        parsed_row: list[CellValue] = []
        for x, raw_value in enumerate(row):
            if not isinstance(raw_value, int) or raw_value not in PRODUCTION_VALUES_TO_INTERNAL:
                raise MapImportError(
                    "map_data の値は0、1、2、3、4のいずれかである必要があります。",
                    Position(x=x, y=y),
                )
            position = Position(x=x, y=y)
            if raw_value == 3:
                start_positions.append(position)
            if raw_value == 4:
                opponent_positions.append(position)
            parsed_row.append(PRODUCTION_VALUES_TO_INTERNAL[raw_value])
        parsed_rows.append(tuple(parsed_row))

    if len(start_positions) == 0:
        raise MapImportError("自キャラ開始位置 3 は1つ必要です。")
    if len(start_positions) > 1:
        raise MapImportError(
            "自キャラ開始位置 3 は1つだけである必要があります。",
            start_positions[1],
        )
    if len(opponent_positions) > 1:
        raise MapImportError(
            "相手開始位置 4 は1つ以下である必要があります。",
            opponent_positions[1],
        )

    return (
        tuple(parsed_rows),
        start_positions[0],
        opponent_positions[0] if opponent_positions else None,
    )


def _production_rows_from_map(map_data: MapData) -> list[list[int]]:
    rows = [[INTERNAL_VALUES_TO_PRODUCTION[value] for value in row] for row in map_data.grid]
    rows[map_data.start.y][map_data.start.x] = 3
    hot_position = map_data.opponent_start or point_symmetric_position(map_data.start)
    if hot_position != map_data.start:
        rows[hot_position.y][hot_position.x] = 4
    return rows


def _optional_positive_int(raw_value: Any) -> int | None:
    if isinstance(raw_value, bool) or not isinstance(raw_value, int) or raw_value <= 0:
        return None
    return raw_value


def _optional_metadata_position(raw_value: Any) -> Position | None:
    if not isinstance(raw_value, dict):
        return None
    x = raw_value.get("x")
    y = raw_value.get("y")
    if isinstance(x, bool) or isinstance(y, bool):
        return None
    if not isinstance(x, int) or not isinstance(y, int):
        return None
    return Position(x=x, y=y)
