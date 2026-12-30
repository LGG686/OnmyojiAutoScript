"""拟人化滑动轨迹生成器。

设计目标：
- 保持主轴起终点与位移不变，便于任务按原有位置/次数确认结果；
- 每次调用独立随机：横向偏移方向、幅度、起落点、速度起伏、微颤都不复用；
- 轨迹不是固定单侧弧线，而是通过多个正负交替的控制点产生不规则左右修正；
- 起点、终点法向偏移严格为 0，主轴单调不回退，终点前减速，避免松手甩飞。

参考拟人触控研究中的常见做法：用多控制点样条（B-spline / 随机样条）替代固定
Bezier 弧线，叠加速度波动与微颤，并让起点/终点在安全区域内分散。
"""

import numpy as np

from module.logger import logger

SCREEN_WIDTH = 1280
SCREEN_HEIGHT = 720


def _log_human_trail(start, end, duration, steps):
    trail = ';'.join(f'{point[0]},{point[1]}' for point, _ in steps)
    logger.info(
        f'HumanTrail ({int(start[0])},{int(start[1])}) -> '
        f'({int(end[0])},{int(end[1])}) duration={duration:.3f}s '
        f'points={len(steps)} trail={trail}'
    )


def _hermite_interpolate(nodes_x, nodes_y, x):
    """非均匀节点的三次 Hermite 插值；两端切线为 0，避免起手/收手横向甩动。"""
    nodes_x = np.asarray(nodes_x, dtype=float)
    nodes_y = np.asarray(nodes_y, dtype=float)
    x = np.asarray(x, dtype=float)
    n = len(nodes_x)
    if n == 2:
        return np.zeros_like(x)

    slopes = np.zeros(n, dtype=float)
    for i in range(1, n - 1):
        h_prev = nodes_x[i] - nodes_x[i - 1]
        h_next = nodes_x[i + 1] - nodes_x[i]
        d_prev = (nodes_y[i] - nodes_y[i - 1]) / h_prev
        d_next = (nodes_y[i + 1] - nodes_y[i]) / h_next
        slopes[i] = (d_prev * h_next + d_next * h_prev) / (h_prev + h_next)

    # 两端切线固定为 0，保证起终点横向速度为 0
    slopes[0] = 0.0
    slopes[-1] = 0.0

    idx = np.clip(np.searchsorted(nodes_x, x, side='right') - 1, 0, n - 2)
    x0 = nodes_x[idx]
    x1 = nodes_x[idx + 1]
    h = np.maximum(x1 - x0, 1e-6)
    t = np.clip((x - x0) / h, 0.0, 1.0)
    t2 = t * t
    t3 = t2 * t
    h00 = 2 * t3 - 3 * t2 + 1
    h10 = t3 - 2 * t2 + t
    h01 = -2 * t3 + 3 * t2
    h11 = t3 - t2
    return (h00 * nodes_y[idx] + h10 * h * slopes[idx]
            + h01 * nodes_y[idx + 1] + h11 * h * slopes[idx + 1])


def generate_human_swipe_steps(p1, p2, duration, *, max_lateral=None):
    """生成拟人化拖动手势的移动步骤。

    Returns:
        list[tuple[tuple[int, int], float]]:
            每一项为 ((x, y), wait_seconds)，不包含初始 down；最后一个点严格等于 p2。
    """
    p1 = np.asarray(p1, dtype=float)
    p2 = np.asarray(p2, dtype=float)
    duration = max(float(duration), 0.01)

    delta = p2 - p1
    distance = float(np.linalg.norm(delta))
    target = np.rint(p2).astype(int).tolist()
    if distance < 1.0:
        steps = [((int(target[0]), int(target[1])), duration)]
        _log_human_trail(
            (int(round(p1[0])), int(round(p1[1]))), target, duration, steps)
        return steps

    tangent = delta / distance
    normal = np.array([-tangent[1], tangent[0]], dtype=float)

    # 轨迹点密度：约每 7~12px 一个事件，总点数受控保证各通道耗时可控
    spacing = float(np.random.uniform(7.0, 12.0))
    point_count = int(np.clip(round(distance / spacing), 16, 40))
    time_grid = np.linspace(0.0, 1.0, point_count + 1)
    step_t = time_grid[1:]

    # 主轴进度：smoothstep + 小幅随机速度起伏，保持单调、两端速度趋近 0
    progress = None
    for _ in range(8):
        eps = float(np.random.uniform(0.008, 0.030))
        freq = float(np.random.uniform(0.7, 1.8))
        phase = float(np.random.uniform(0.0, 2.0 * np.pi))
        window = 16.0 * (time_grid * (1.0 - time_grid)) ** 2
        candidate = (3.0 * time_grid ** 2 - 2.0 * time_grid ** 3
                     + eps * np.sin(2.0 * np.pi * freq * time_grid + phase) * window)
        candidate[0] = 0.0
        candidate[-1] = 1.0
        if np.all(np.diff(candidate) > 0):
            progress = candidate
            break
    if progress is None:
        progress = 3.0 * time_grid ** 2 - 2.0 * time_grid ** 3
    progress = np.clip(progress, 0.0, 1.0)
    progress[-1] = 1.0
    step_progress = progress[1:]

    # 横向随机样条：3~4 个内部控制点，正负方向随机且至少左右都出现
    if max_lateral is None:
        max_lateral = float(np.clip(distance * 0.032, 1.5, 24.0))
    max_lateral = float(max_lateral)

    inner_count = int(np.random.choice((2, 3, 4))) if distance < 90 else int(np.random.choice((3, 4)))
    for _ in range(12):
        inner_u = np.sort(np.random.uniform(0.10, 0.90, inner_count))
        if np.all(np.diff(np.concatenate(([0.0], inner_u, [1.0]))) > 0.08):
            break
    else:
        inner_u = np.linspace(0.18, 0.82, inner_count)

    signs = np.random.choice((-1.0, 1.0), size=inner_count)
    if inner_count >= 2 and np.all(signs == signs[0]):
        signs[np.random.randint(inner_count)] *= -1.0
    amplitudes = np.random.uniform(0.45, 1.0, size=inner_count) * max_lateral
    inner_lat = signs * amplitudes

    nodes_u = np.concatenate(([0.0], inner_u, [1.0]))
    nodes_lat = np.concatenate(([0.0], inner_lat, [0.0]))
    lateral = _hermite_interpolate(nodes_u, nodes_lat, step_progress)

    # 轻微高频手抖，两端淡出到 0
    jitter_sigma = float(np.random.uniform(0.12, 0.28))
    jitter = np.random.normal(0.0, jitter_sigma, point_count) * np.sin(np.pi * step_progress)
    lateral = lateral + jitter
    lateral = np.clip(lateral, -max_lateral, max_lateral)
    lateral[-1] = 0.0

    points = p1[None, :] + delta[None, :] * step_progress[:, None] + normal[None, :] * lateral[:, None]
    # 兼顾 1280x720 横屏与 720x1280 竖屏（OASAOS 竖屏任务），不写死单一分辨率
    max_y = 1279 if max(p1[1], p2[1]) > 720 else 719
    max_x = 719 if max(p1[1], p2[1]) > 720 else 1279
    points = np.clip(np.rint(points), (0, 0), (max_x, max_y)).astype(int)
    points[-1] = np.asarray(target, dtype=int)

    # 每步时间轻微抖动但总时长严格归一
    weights = np.random.uniform(0.88, 1.12, point_count)
    waits = weights / weights.sum() * duration
    steps = [((int(point[0]), int(point[1])), float(wait))
             for point, wait in zip(points, waits)]
    _log_human_trail(
        (int(round(p1[0])), int(round(p1[1]))), target, duration, steps)
    return steps


# 兼容不同调用方的命名
human_swipe_steps = generate_human_swipe_steps
