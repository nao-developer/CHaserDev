import random
from collections.abc import Iterable
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from server.models import (
    BLOCK,
    FLOOR,
    ITEM,
    MAP_HEIGHT,
    MAP_WIDTH,
    START,
    MapData,
    MutableGrid,
    Position,
    point_symmetric_position,
)

CENTER = Position(x=MAP_WIDTH // 2, y=MAP_HEIGHT // 2)
MAX_ITEMS = MAP_WIDTH * MAP_HEIGHT - 2
MAX_BLOCKS = MAP_WIDTH * MAP_HEIGHT - 3
BOARD_MASK = (1 << (MAP_WIDTH * MAP_HEIGHT)) - 1
LEFT_EDGE = sum(1 << (y * MAP_WIDTH) for y in range(MAP_HEIGHT))
RIGHT_EDGE = LEFT_EDGE << (MAP_WIDTH - 1)


class MapGenerationError(ValueError):
    pass


@dataclass(frozen=True)
class _ItemGroup:
    mask: int
    halo: int
    size: int


def generate_competition_map(
    item_count: int,
    cool: Position,
    *,
    block_count: int,
    rng: random.Random | None = None,
) -> MapData:
    if type(item_count) is not int or not 7 <= item_count <= MAX_ITEMS - 2 or item_count % 2 == 0:
        raise MapGenerationError("配置アイテム数は7〜251の奇数を指定してください。")
    if not _inside(cool) or cool == CENTER:
        raise MapGenerationError("COOL開始位置は盤面内の中央以外のマスを指定してください。")
    if type(block_count) is not int or not 2 <= block_count <= MAX_BLOCKS or block_count % 2:
        raise MapGenerationError(f"ブロック数は2〜{MAX_BLOCKS}の偶数を指定してください。")
    if item_count + block_count > MAX_ITEMS:
        raise MapGenerationError(f"アイテム数とブロック数の合計は{MAX_ITEMS}以下にしてください。")
    return _generate_pattern_c(item_count, cool, rng or random.Random(), block_count)


def _inside(position: Position) -> bool:
    return 0 <= position.x < MAP_WIDTH and 0 <= position.y < MAP_HEIGHT


def _pair(position: Position) -> Position:
    opposite = point_symmetric_position(position)
    return min((position, opposite), key=lambda cell: (cell.y, cell.x))


def _neighbors(position: Position, *, diagonal: bool = False) -> set[Position]:
    return {
        neighbor
        for dy in range(-1, 2)
        for dx in range(-1, 2)
        if (dx or dy) and (diagonal or abs(dx) + abs(dy) == 1)
        if _inside(neighbor := Position(x=position.x + dx, y=position.y + dy))
    }


def _neighbor_pairs(position: Position, *, diagonal: bool = False) -> set[Position]:
    return {_pair(cell) for cell in _neighbors(position, diagonal=diagonal)}


def _shuffled(cells: set[Position], rng: random.Random) -> list[Position]:
    result = sorted(cells, key=lambda cell: (cell.y, cell.x))
    rng.shuffle(result)
    return result


def _cells_mask(cells: Iterable[Position]) -> int:
    mask = 0
    for cell in cells:
        mask |= 1 << (cell.y * MAP_WIDTH + cell.x)
    return mask


def _symmetric_mask(cells: Iterable[Position]) -> int:
    return _cells_mask(
        position for cell in cells for position in (cell, point_symmetric_position(cell))
    )


def _halo(mask: int, *, diagonal: bool = False) -> int:
    # Edge masks prevent horizontal shifts from wrapping into another row.
    horizontal = mask | ((mask & ~LEFT_EDGE) >> 1) | ((mask & ~RIGHT_EDGE) << 1)
    vertical = horizontal if diagonal else mask
    return (horizontal | (vertical >> MAP_WIDTH) | (vertical << MAP_WIDTH)) & BOARD_MASK


def _reachable_mask(start: Position, blocked: int) -> int:
    passable = BOARD_MASK & ~blocked
    reached = _cells_mask((start,)) & passable
    while (expanded := _halo(reached) & passable) != reached:
        reached = expanded
    return reached


def _valid_nearby_items(items: int, near: int) -> bool:
    local = items & near
    count = local.bit_count()
    if count > 2:
        return False
    if count == 2:
        first = local & -local
        return not _halo(first, diagonal=True) & (local ^ first)
    return True


@lru_cache(maxsize=3)
def _group_templates(kind: Literal["rail", "dense", "single"]) -> tuple[_ItemGroup, ...]:
    if kind == "dense":
        shapes = [(2, 2), (3, 2), (2, 3)]
    elif kind == "single":
        shapes = [(1, 1)]
    else:
        shapes = [(length, 1) for length in range(2, 7)] + [(1, length) for length in range(2, 7)]
    groups: dict[int, _ItemGroup] = {}
    center_mask = _cells_mask((CENTER,))
    for width, height in shapes:
        for y in range(MAP_HEIGHT - height + 1):
            for x in range(MAP_WIDTH - width + 1):
                cells = [
                    Position(x=x + dx, y=y + dy) for dy in range(height) for dx in range(width)
                ]
                original = _cells_mask(cells)
                opposite = _cells_mask(point_symmetric_position(cell) for cell in cells)
                mask = original | opposite
                if mask & center_mask or _halo(original, diagonal=True) & opposite:
                    continue
                groups.setdefault(
                    mask, _ItemGroup(mask, _halo(mask, diagonal=True), width * height)
                )
    return tuple(groups.values())


def _choose_group(
    templates: tuple[_ItemGroup, ...],
    forbidden: int,
    remaining: int,
    rng: random.Random,
    *,
    dense: bool = False,
    items: int = 0,
    near: int = 0,
    require_near: bool = False,
) -> _ItemGroup | None:
    choices: dict[int, list[_ItemGroup]] = {}
    for group in templates:
        if (
            group.size <= remaining
            and remaining - group.size != 1
            and not group.mask & forbidden
            and _valid_nearby_items(items | group.mask, near)
            and (not require_near or group.mask & near)
        ):
            choices.setdefault(group.size, []).append(group)
    if not choices:
        return None
    weights = {4: 90, 6: 10} if dense else {1: 1, 2: 35, 3: 35, 4: 24, 5: 4, 6: 2}
    sizes = list(choices)
    size = rng.choices(sizes, weights=[weights[size] for size in sizes], k=1)[0]
    return rng.choice(choices[size])


def _grouped_pairs(
    item_count: int,
    cool: Position,
    block_candidates: set[Position],
    rng: random.Random,
) -> tuple[set[Position], set[Position]]:
    players = _symmetric_mask((cool,))
    near_player = _cells_mask(_neighbors(cool, diagonal=True))
    center = _cells_mask((CENTER,))
    center_halo = _halo(center, diagonal=True)

    rails = _group_templates("rail")
    rectangles = _group_templates("dense")
    singles = _group_templates("single")
    nearby_blocks = block_candidates & _neighbor_pairs(cool, diagonal=True)
    if not nearby_blocks:
        raise MapGenerationError("パターンCでは開始位置の周囲にブロックを配置できません。")
    for _ in range(32):
        blocks = {rng.choice(_shuffled(nearby_blocks, rng))}
        items = center
        forbidden = players | center_halo | _symmetric_mask(blocks)
        remaining = (item_count - 1) // 2
        isolated_left = rng.randint(1, max(1, (item_count - 5) // 4))
        while isolated_left:
            single = _choose_group(
                singles, forbidden, remaining, rng, items=items, near=near_player
            )
            if single is None:
                break
            items |= single.mask
            forbidden |= single.halo
            remaining -= single.size
            isolated_left -= 1
        if isolated_left:
            continue
        if remaining:
            first = _choose_group(
                rails,
                forbidden,
                remaining,
                rng,
                items=items,
                near=near_player,
                require_near=not bool(items & near_player),
            )
            if first is None:
                continue
            items |= first.mask
            forbidden |= first.halo
            remaining -= first.size

        # Dense patches are optional and limited to one point-symmetric pair per map.
        if remaining >= 4 and rng.random() < 0.08:
            rectangle = _choose_group(
                rectangles, forbidden, remaining, rng, dense=True, items=items, near=near_player
            )
            if rectangle is not None:
                items |= rectangle.mask
                forbidden |= rectangle.halo
                remaining -= rectangle.size
        while remaining:
            group = _choose_group(rails, forbidden, remaining, rng, items=items, near=near_player)
            if group is None:
                break
            items |= group.mask
            forbidden |= group.halo
            remaining -= group.size
        if remaining == 0:
            pairs = {
                _pair(Position(x=x, y=y))
                for y in range(MAP_HEIGHT)
                for x in range(MAP_WIDTH)
                if items & (1 << (y * MAP_WIDTH + x))
            } - {CENTER}
            return pairs, blocks
    raise MapGenerationError(
        f"パターンCでは現在の開始位置と{item_count}個のアイテムで"
        "8方向の非接触を含む配置条件を満たせませんでした。"
        "個数を減らすかCOOL開始位置を変更してください。"
    )


def _place_reachable_blocks(
    cool: Position,
    items: set[Position],
    candidates: set[Position],
    mandatory: set[Position],
    rng: random.Random,
    block_count: int,
) -> set[Position]:
    item_mask = _symmetric_mask(items | {CENTER})
    required = item_mask | _symmetric_mask((cool,))
    target = block_count // 2
    if target < len(mandatory):
        raise MapGenerationError("必須の周辺ブロックを指定個数で配置できません。")
    if target > len(candidates):
        raise MapGenerationError(
            f"ブロック数の下限（{block_count}個）を満たす配置場所がありません。"
            "アイテム数を減らすかCOOL開始位置を変更してください。"
        )
    initial_blocked = _symmetric_mask(mandatory)
    if _reachable_mask(cool, initial_blocked) & required != required:
        raise MapGenerationError(
            "必須ブロックの配置でアイテムへ到達できません。開始位置を変更してください。"
        )
    for _ in range(32):
        blocks = set(mandatory)
        blocked = initial_blocked
        for cell in _shuffled(candidates - blocks, rng):
            if len(blocks) >= target:
                break
            proposed = blocked | _symmetric_mask((cell,))
            if _reachable_mask(cool, proposed) & required == required:
                blocks.add(cell)
                blocked = proposed
        if len(blocks) == target:
            return blocks
    raise MapGenerationError(
        "全アイテムへの到達条件を守りながら"
        f"ブロックを{block_count}個配置できませんでした。"
        "アイテム数を減らすかCOOL開始位置を変更してください。"
    )


def _block_candidates(cool: Position, pairs: set[Position]) -> set[Position]:
    search_tips = {
        _pair(tip)
        for player in (cool, point_symmetric_position(cool))
        for dy in (-9, 9)
        if _inside(tip := Position(x=player.x, y=player.y + dy))
    }
    return {
        cell
        for cell in pairs - search_tips
        if 0 < cell.x < MAP_WIDTH - 1 and 0 < cell.y < MAP_HEIGHT - 1
    }


def _generate_pattern_c(
    item_count: int,
    cool: Position,
    rng: random.Random,
    block_count: int,
) -> MapData:
    hot = point_symmetric_position(cool)
    available = {_pair(Position(x=x, y=y)) for y in range(MAP_HEIGHT) for x in range(MAP_WIDTH)} - {
        CENTER,
        _pair(cool),
    }
    block_candidates = _block_candidates(cool, available)
    items, blocks = _grouped_pairs(item_count, cool, block_candidates, rng)

    # 四方閉塞で開始しないよう、両プレイヤーに対称な脱出先を1マス確保する。
    escape = rng.choice(_shuffled(_neighbor_pairs(cool) - {_pair(cool)} - blocks, rng))
    possible_blocks = block_candidates - items - {escape}
    blocks = _place_reachable_blocks(cool, items, possible_blocks, blocks, rng, block_count)

    grid: MutableGrid = [[FLOOR for _ in range(MAP_WIDTH)] for _ in range(MAP_HEIGHT)]
    for value, cells in ((ITEM, items | {CENTER}), (BLOCK, blocks)):
        for cell in cells:
            opposite = point_symmetric_position(cell)
            grid[cell.y][cell.x] = value
            grid[opposite.y][opposite.x] = value
    grid[cool.y][cool.x] = START
    return MapData(
        name="random-c.json",
        grid=tuple(tuple(row) for row in grid),
        start=cool,
        opponent_start=hot,
        turn_limit=100,
    )
