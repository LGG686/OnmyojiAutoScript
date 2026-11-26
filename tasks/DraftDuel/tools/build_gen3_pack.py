"""把 gen3 分享包（01/02/03 Markdown + 04 JSON）解析为单个 gen3_pack.json。

运行：
    python tasks/DraftDuel/tools/build_gen3_pack.py
分享包更新后重新运行即可，输出文件整体重写，不要手工编辑 gen3_pack.json。
所有式神名统一转换为本地 catalog 规范名（NAME_ALIASES 维护异名映射）。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

DRAFT_DIR = Path(__file__).resolve().parents[1]
PACK_DIR = Path(__file__).resolve().parents[4] / '协同对弈_0.0.816_gen3_选卡与上阵策略分享包'
OUT_PATH = DRAFT_DIR / 'gen3_pack.json'

# 分享包名 -> 本地 catalog 名
NAME_ALIASES = {
    '晨晖惠比寿': '晨辉惠比寿',
    '萤草': '莹草',
    '蜜桃&芥子': '蜜桃芥子',
    '夏目&猫老师': '夏目猫老师',
    '晴思日和坊': '情思日和坊',
    '神乐&定春': '神乐定春',
    '镜音铃·连': '镜音铃连',
    '弈': '奕',
}

HERO_RE = re.compile(r'\*\*(.+?)\*\* \((\d+)\)')
TABLE_ROW_RE = re.compile(r'^\|(.+)\|\s*$')
SOUL_ENTRY_RE = re.compile(
    r'\*\*(.+?)\*\*\(([+-][\d.]+),\s*胜(\d+)%,\s*n=(\d+)\)')
TEMPLATE_SCORE_RE = re.compile(r'`([+-]?[\d.]+)`')


def local_name(name: str) -> str:
    return NAME_ALIASES.get(name.strip(), name.strip())


def parse_number(text: str):
    text = text.strip().replace(',', '')
    if text in ('', '-'):
        return None
    try:
        if '.' in text:
            return float(text)
        return int(text)
    except ValueError:
        return None


def parse_signed(text: str):
    value = parse_number(text.replace('+', ''))
    return float(value) if isinstance(value, (int, float)) else None


def split_row(line: str) -> list[str]:
    return [cell.strip() for cell in TABLE_ROW_RE.match(line).group(1).split('|')]


def parse_hero_table() -> dict:
    """01：238 式神综合分档表。"""
    heroes = {}
    for line in (PACK_DIR / '01_全式神分档与实测功能表.md').read_text(
            encoding='utf-8').splitlines():
        if not line.startswith('|') or '**' not in line:
            continue
        match = HERO_RE.search(line)
        if not match:
            continue
        cells = split_row(line)
        if len(cells) != 12:
            continue
        share_name = match.group(1)
        name = local_name(share_name)
        tier_match = re.match(r'(T\d)', cells[1])
        soul_cell = cells[5]
        soul_name = soul_cell.split('(')[0].strip()
        soul_score = parse_signed(soul_cell.split('(')[1].rstrip(')')) if '(' in soul_cell else None
        fire_gen, fire_cost = (None, None)
        if '/' in cells[9]:
            left, right = cells[9].split('/')
            fire_gen, fire_cost = parse_number(left), parse_number(right)
        control, shield = (None, None)
        if '/' in cells[10]:
            left, right = cells[10].split('/')
            control, shield = parse_number(left), parse_number(right)
        tags = [tag.strip() for tag in cells[11].split('、') if tag.strip()]
        heroes[name] = {
            'rank': parse_number(cells[0]),
            'tier': tier_match.group(1) if tier_match else None,
            'position': cells[3],
            'model_score': parse_signed(cells[4]),
            'best_soul': local_name(soul_name) if soul_name else None,
            'best_soul_score': soul_score,
            'win_rate': parse_number(cells[6]),
            'avg_damage': parse_number(cells[7]),
            'avg_heal': parse_number(cells[8]),
            'fire_gen': fire_gen,
            'fire_cost': fire_cost,
            'control': control,
            'shield': shield,
            'tags': tags,
        }
    return heroes


def parse_pair_table(lines: list[str]) -> list[list]:
    pairs = []
    for line in lines:
        if not line.startswith('|') or '+' not in line:
            continue
        cells = split_row(line)
        if len(cells) != 3 or not cells[0].isdigit():
            continue
        names = [local_name(part) for part in cells[1].split(' + ')]
        if len(names) != 2:
            continue
        weight_match = re.search(r'`([+-][\d.]+)`', cells[2])
        if not weight_match:
            continue
        pairs.append([names[0], names[1], float(weight_match.group(1))])
    return pairs


def parse_pairs() -> tuple[list, list]:
    """02：正向配合 Top25 与负向冲突 Top15。"""
    text = (PACK_DIR / '02_功能闭环与翻牌针对手册.md').read_text(encoding='utf-8')
    sections = re.split(r'^###\s+', text, flags=re.MULTILINE)
    synergy = conflict = []
    for section in sections:
        body = section.splitlines()
        if section.startswith('正向配合'):
            synergy = parse_pair_table(body)
        elif section.startswith('负向冲突'):
            conflict = parse_pair_table(body)
    return synergy, conflict


def parse_template_table() -> dict:
    """03：每式神御魂内部排序、最优/最差模板分与极差。"""
    result = {}
    for line in (PACK_DIR / '03_全式神官方合法模板优劣速查表.md').read_text(
            encoding='utf-8').splitlines():
        if not line.startswith('|') or '**' not in line:
            continue
        match = HERO_RE.search(line)
        if not match:
            continue
        cells = split_row(line)
        if len(cells) != 7:
            continue
        name = local_name(match.group(1))
        souls = [
            {'soul': local_name(item.group(1)),
             'score': float(item.group(2)),
             'win_rate': int(item.group(3)) / 100,
             'samples': int(item.group(4))}
            for item in SOUL_ENTRY_RE.finditer(cells[3])
        ]
        best_scores = TEMPLATE_SCORE_RE.findall(cells[4])
        worst_scores = TEMPLATE_SCORE_RE.findall(cells[5])
        range_match = TEMPLATE_SCORE_RE.search(cells[6])
        result[name] = {
            'template_count': parse_number(cells[2]),
            'soul_order': souls,
            'best_template_score': float(best_scores[0]) if best_scores else None,
            'worst_template_score': float(worst_scores[0]) if worst_scores else None,
            'score_range': float(range_match.group(1)) if range_match else None,
        }
    return result


def parse_groups() -> dict:
    """04：机制分组，名字去 ID 后缀并转本地名。"""
    source = json.loads((PACK_DIR / '04_机制标签与御魂分类表.json').read_text(
        encoding='utf-8'))
    group_key_map = {
        '全部供火位_fire_providers_all': 'fire_providers',
        '纯火位_pure_fire_slots': 'pure_fire',
        '幻境互顶式神_realm_conflict_heroes': 'realm_conflict',
        '双火幻境严禁同上_fire_realm_clash_heroes': 'fire_realm_clash',
        '召唤物占格冲突_summon_slot_users': 'summon',
        '团队拉条推条节奏位_tempo_pull_push_heroes': 'tempo',
        '保护续航护盾位_protection_heroes': 'protection',
    }
    groups = {}
    for source_key, target_key in group_key_map.items():
        groups[target_key] = [
            local_name(re.sub(r'\(\d+\)$', '', item))
            for item in source['hero_groups'][source_key]
        ]
    return groups, source['soul_taxonomy']


def main() -> None:
    heroes = parse_hero_table()
    synergy, conflict = parse_pairs()
    templates = parse_template_table()
    groups, soul_taxonomy = parse_groups()

    catalog = json.loads((DRAFT_DIR / 'catalog.json').read_text(encoding='utf-8'))
    catalog_names = {row['name'] for row in catalog['entries']}
    all_names = set(heroes) | set(groups and sum(groups.values(), []))
    unknown = sorted(name for name in all_names if name not in catalog_names)
    if unknown:
        raise SystemExit(f'存在本地 catalog 无法识别的式神名: {unknown}')
    if len(heroes) != 238:
        raise SystemExit(f'01 解析式神数应为 238，实际 {len(heroes)}')

    pack = {
        'version': 'live-816-gen3@0.0.816',
        'based_on_battles': 25969,
        'name_aliases': NAME_ALIASES,
        'heroes': heroes,
        'groups': groups,
        'synergy_pairs': synergy,
        'conflict_pairs': conflict,
        'template_souls': templates,
        'soul_taxonomy': soul_taxonomy,
    }
    OUT_PATH.write_text(json.dumps(pack, ensure_ascii=False, indent=1),
                        encoding='utf-8')
    print(f'written {OUT_PATH} with {len(heroes)} heroes, '
          f'{len(synergy)} synergy pairs, {len(conflict)} conflict pairs')


if __name__ == '__main__':
    main()
