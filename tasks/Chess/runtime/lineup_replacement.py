"""局内阵容替代接口。仅更新逻辑状态，不识图、不点击。

购买、上阵、装备和清理统一读取 replacement_lineup，
并将 lineup_replacements 的键作为禁买、禁上阵、待售卖名单。
清除上阵记录不代表实际下阵；棋盘占用、人数仍须从画面读取。
出售完成后再重新识别回到手牌的装备，本接口不凭空登记手牌。
"""

from copy import deepcopy
from dataclasses import dataclass

from tasks.Chess.runtime.state import ChessGameState
from tasks.Chess.strategy.shikigami_catalog import build_lineup_shikigami, resolve_shikigami


@dataclass(frozen=True)
class LineupReplacementResult:
    changed: bool
    source: str
    target: str
    position: int


def replace_lineup_shikigami(
    state: ChessGameState,
    base_strategy: dict,
    source: str,
    target: str,
) -> LineupReplacementResult:
    """单向替换本局有效阵容，支持中文名或内部名称。

    首次调用复制 base_strategy，之后基于本局替代结果操作。所有参数
    检查通过后才写状态；重复的同向调用不再清理已上阵的新式神。
    仅继承配置站位，不继承权重、装备偏好或已装备属性。
    begin_game() 会清除全部替代状态。调用方负责触发时机和游戏操作。
    """
    old_entry, new_entry = resolve_shikigami(source), resolve_shikigami(target)
    if old_entry is None or new_entry is None:
        raise ValueError(f'替代式神不存在：{source} -> {target}')
    source, target = old_entry.romaji, new_entry.romaji
    if source == target:
        raise ValueError('替代前后不能是同一式神')
    strategy = state.replacement_lineup if state.replacement_lineup is not None else base_strategy
    units = strategy['shikigami']
    previous = state.lineup_replacements.get(source)
    if previous == target and target in units:
        return LineupReplacementResult(False, source, target, int(units[target]['position']))
    if previous is not None or target in state.lineup_replacements:
        raise ValueError('已淘汰式神不能重新加入或再次发起替代')
    if source not in units:
        raise ValueError(f'原式神不在当前阵容中：{source}')
    if target in units:
        raise ValueError(f'目标式神已在当前阵容中：{target}')

    position = int(units[source]['position'])
    replacement = build_lineup_shikigami({target: {'position': position}})[target]
    replacement['preferred_emblems'] = ()
    # 上位卡可有独立配置；绝不从下位卡拷贝装备或运行属性。
    configured = strategy.get('replacement_shikigami', {}).get(target)
    if configured is not None:
        replacement = deepcopy(configured)
        replacement['position'] = position
    updated = deepcopy(strategy)
    updated['shikigami'] = {
        (target if name == source else name): (replacement if name == source else config)
        for name, config in updated['shikigami'].items()
    }

    # 新式神也须从未上阵、无装备状态开始，不能复用残留记录。
    cleared_positions = {position}
    for name in (source, target):
        actual = state.board_actual_positions.pop(name, None)
        if actual is not None:
            cleared_positions.add(actual)
        state.board_lineup_names.discard(name)
        state.board_shikigami_attributes.pop(name, None)
        prefix = f'CHESS_DEPLOY_{name.upper()}_SET_'
        state.drag_pending.difference_update({
            action for action in state.drag_pending if action.startswith(prefix)
        })
    # 其他已确认单位的实际位置（包括特殊单位）仍然保留。
    occupied = set(state.board_actual_positions.values())
    occupied.update(unit.get('position') for unit in state.board_special_units.values())
    state.player_deployed_positions.difference_update(cleared_positions - occupied)
    state.replacement_vacate_positions[target] = cleared_positions - occupied
    state.replacement_lineup = updated
    state.lineup_replacements[source] = target
    return LineupReplacementResult(True, source, target, position)
