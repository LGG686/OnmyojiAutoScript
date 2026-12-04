"""Use simulation weights when the visible cards resolve to full templates."""
from itertools import combinations, product

from module.logger import logger
from tasks.DraftDuel.strategy import lineup
from tasks.DraftDuel.strategy.panel_weights import model, panel_stats, template_for

# gen3 排名修正系数：panel_model 是本地 round=50 训练产物，部分式神（如歌留多/市加美）
# 与 gen3 遥测排序倒挂；用 gen3 模型分做小幅线性修正，不改动 panel_model 本身。
GEN3_DRAFT_ADJUST_SCALE = 0.4
_GEN3_PAIR_CACHE = None


def _stats_from_panels(panels, name):
    for panel in panels or ():
        if panel and panel.get('name') == name:
            value = panel_stats(panel)
            if value:
                return value
    return None


def _transcript_stats(transcript):
    """已选式神的面板数据：只取当轮解析到完整模板的那些轮次。"""
    stats = {}
    rows = transcript.values() if isinstance(transcript, dict) else (transcript or ())
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = row.get('pick')
        if not name or name in stats:
            continue
        value = _stats_from_panels(row.get('panels'), name)
        if value:
            stats[name] = value
    return stats


def _clean_stats(stats):
    """协同交换的候选面板：只接受完整三元组，速度和防御必须是整数。"""
    if not isinstance(stats, dict):
        return {}
    clean = {}
    for name, value in stats.items():
        if not isinstance(name, str) or not isinstance(value, dict):
            continue
        soul, speed, defense = value.get('soul'), value.get('speed'), value.get('defense')
        if isinstance(soul, str) and type(speed) is int and type(defense) is int:
            clean[name] = {'soul': soul, 'speed': speed, 'defense': defense}
    return clean


def _field_maps(*sources):
    stats = {}
    for source in sources:
        stats.update(_clean_stats(source))
    return ({name: value['soul'] for name, value in stats.items()},
            {name: value['speed'] for name, value in stats.items()},
            {name: value['defense'] for name, value in stats.items()})


def _gen3_hero(name):
    return lineup.GEN3_PACK.get('heroes', {}).get(name, {})


def _gen3_pair_table():
    global _GEN3_PAIR_CACHE
    if _GEN3_PAIR_CACHE is None:
        table = {}
        for a, b, weight in lineup.GEN3_PACK.get('synergy_pairs', ()):
            table[frozenset((a, b))] = weight
        for a, b, weight in lineup.GEN3_PACK.get('conflict_pairs', ()):
            table[frozenset((a, b))] = weight
        _GEN3_PAIR_CACHE = table
    return _GEN3_PAIR_CACHE


def choose_pick(owner, offers, team=(), *, template_keys=None, panel_stats=None):
    offers = tuple(offers)
    souls, speeds, defenses = _field_maps(
        _transcript_stats(getattr(owner, '_draft_transcript', {})), panel_stats)
    if template_keys:
        candidates = [(name, template_for(name, template_keys.get(name))) for name in offers if name not in team]
        if candidates and all(row for _, row in candidates):
            def adjusted(item):
                name, row = item
                return (row.get('draft') or 0.) + _gen3_hero(name).get('model_score', 0) * GEN3_DRAFT_ADJUST_SCALE
            name, row = max(candidates, key=adjusted)
            return lineup.Pick(name, adjusted((name, row)),
                               ('模板选卡权重 + gen3 排名修正', row['key']), ())
    return lineup.choose_pick(offers, team=team, souls=souls, speeds=speeds, defenses=defenses)


def _rows(names, transcript):
    if isinstance(transcript, dict):
        transcript = transcript.values()
    keys = {row.get('pick'): row.get('template_key') for row in transcript if isinstance(row, dict)}
    return {name: template_for(name, keys.get(name)) for name in names}


def _score(rows):
    data, _ = model()
    # 新卡（如大天狗·高天铁羽/百羽凤凰火）只有识别模板、没有训练出的 16 维向量，
    # 这类行只计 bias，组合项跳过，避免整条矩阵路径因为缺一列而失效。
    vectors = [row['vector'] for row in rows if row.get('vector')]
    pair_scores = [sum(x * sum(m * y for m, y in zip(axis, b)) for x, axis in zip(a, data['matrix']))
                   for a, b in combinations(vectors, 2)]
    base = (data['intercept'] + sum(row.get('bias', 0.) or 0. for row in rows) / len(rows)
            + (sum(pair_scores) / len(pair_scores) if pair_scores else 0.))
    # gen3 修正：式神级模型分平均 + 02 手册 pair 权重平均，同口径 ×0.4。
    names = [row['name'] for row in rows]
    single_adj = sum(_gen3_hero(name).get('model_score', 0) for name in names) / len(names)
    pair_table = _gen3_pair_table()
    gen3_pairs = [pair_table.get(frozenset((a, b)), 0) for a, b in combinations(names, 2)]
    pair_adj = sum(gen3_pairs) / len(gen3_pairs) if gen3_pairs else 0
    return base + (single_adj + pair_adj) * GEN3_DRAFT_ADJUST_SCALE


def _lineups(names, locked, size):
    return [group for group in combinations(names, size) if set(locked).issubset(group)]


def _log_composition(names):
    counts = lineup.composition_counts(names)
    tags = [f'{label}×{counts[tag]}' for tag, label in lineup.ROLE_LABELS.items() if counts[tag]]
    total = sum(counts[tag] for tag in lineup.ROLE_LABELS)
    logger.info(f'DraftDuel 阵容标签 {len(tags)}/7 类、共 {total} 个 | {", ".join(tags)} | '
                f'保护合计×{counts["protect"]} | 多样性分 {lineup.role_diversity_score(counts):+.3f}')


def plan_lineup(owner, available, *, team_size=3, locked=(), field_weights=None):
    available, locked = tuple(available), tuple(locked)
    rows = _rows(available, getattr(owner, '_draft_transcript', {}))
    if team_size == 3 and rows and all(rows.values()):
        groups = _lineups(available, locked, team_size)
        if groups:
            best = max(groups, key=lambda group: _score([rows[name] for name in group]))
            logger.info(f'DraftDuel original matrix solo lineup: {best}')
            return best
    souls, speeds, defenses = _field_maps(
        _transcript_stats(getattr(owner, '_draft_transcript', {})))
    return lineup.plan_lineup(available, team_size=team_size, locked=locked,
                              speeds=speeds, defenses=defenses, souls=souls,
                              field_weights=field_weights)


def plan_duel_lineup(owner, own, mate, *, locked=(), mate_locked=(), field_weights=None):
    own, mate, locked, mate_locked = tuple(own), tuple(mate), tuple(locked), tuple(mate_locked)
    local = getattr(owner, '_draft_transcript', {})
    peer = getattr(owner, '_draft_peer_transcript', ())
    config = getattr(getattr(getattr(owner, 'config', None), 'draft_duel', None), 'draft_duel_config', None)
    from tasks.DraftDuel.config import DraftMatchMode
    if getattr(config, 'match_mode', None) == DraftMatchMode.MEMBER:
        local, peer = peer, local
    own_rows, mate_rows = _rows(own, local), _rows(mate, peer)
    if own_rows and mate_rows and all(own_rows.values()) and all(mate_rows.values()):
        choices = [(a, b) for a, b in product(_lineups(own, locked, 3), _lineups(mate, mate_locked, 3))
                   if len(set(a + b)) == 6]
        if choices:
            def score(choice):
                a, b = choice
                counts = lineup.composition_counts(a + b)
                coverage = lineup.minimum_role_coverage(counts)
                return coverage, (_score([own_rows[n] for n in a] + [mate_rows[n] for n in b])
                                  + lineup.role_diversity_score(counts))
            best = max(choices, key=score)
            logger.info(f'DraftDuel original matrix joint lineup: {best}')
            _log_composition(best[0] + best[1])
            return best
    souls, speeds, defenses = _field_maps(_transcript_stats(local), _transcript_stats(peer))
    best = lineup.plan_duel_lineup(own, mate, locked=locked, mate_locked=mate_locked,
                                   souls=souls, speeds=speeds, defenses=defenses,
                                   field_weights=field_weights,
                                   prioritize_minimum_roles=True)
    _log_composition(best[0] + best[1])
    return best
