# This Python file uses the following encoding: utf-8
import math
import time

import numpy as np

from module.atom.click import RuleClick


class RuleScatter(RuleClick):
    """在多边形内按若干团簇重心做带惯性的正态点击。

    可点区域由若干闭合环的并集组成（``polygon`` 单环或 ``polygons`` 多环），
    再减去若干闭合洞（``holes``）。多个互不相连的区域（例如左下角挖空后
    断开的安全区）以及被包围的内岛都可以用一条规则表达。

    行为模型（贴人类习惯，而不是铺满整个区域）：
    1. 每次任务生成 ``focus_count`` 个团簇重心，重心之间保持最小间距，
       按可点面积加权抽样，保证上下左右都有落点；
    2. 团簇半径按重心到区域边界的距离自适应，最小 55px，不做点击次数收缩，
       所以落点是「一团云」而不是「一个针尖」；
    3. 每次点击先向重心收敛再取正态样本，重心自身缓慢随机游走，
       模拟同一个位置反复点、手指慢慢挪动；
    4. 少量概率整区跳点，制造人类的长尾离群点；
    5. 同一规则的团簇布局在进程内按上一次结果小幅继承，
       长样本不会退化成均匀铺满的点阵。
    """

    _MIN_FOCUS_DISTANCE = 220.0
    _FOCUS_INHERIT_SIGMA = 24.0
    _MIN_RADIUS = 65.0
    _MAX_RADIUS = 220.0
    _RADIUS_TO_BOUNDARY = 2.0
    _SIGMA_RATIO = 0.45
    _CONVERGENCE_RADIUS = 2.0
    _FOCUS_DRIFT_SIGMA = 5.0
    _OUTLIER_PROBABILITY = 0.06
    # 一段连点内基本停在同一个团里，偶尔才换位置：人类不会每下都甩到另一个角落
    _FOCUS_SWITCH_PROBABILITY = 0.12

    # 团簇布局按规则跨任务继承，避免每次任务都重新随机成近似均匀分布。
    _layout_cache: dict = {}

    # 调度器为当前进程维护唯一任务上下文。
    _active_task_name: str | None = None
    _active_task_started_at: float | None = None
    _task_context_generation = 0

    def __init__(
        self,
        roi_front: tuple,
        roi_back: tuple,
        polygon=None,
        focus_count: int = 1,
        functional: bool = False,
        name: str = None,
        polygons=None,
        holes=None,
    ) -> None:
        super().__init__(
            roi_front=roi_front,
            roi_back=roi_back,
            name=name,
            functional=functional,
        )
        if isinstance(focus_count, bool) or not isinstance(focus_count, int) \
                or focus_count <= 0:
            raise ValueError('focus_count must be a positive integer')
        self._rings = self._normalize_rings(polygon, polygons)
        if not self._rings:
            raise ValueError('RuleScatter requires at least one polygon')
        self._holes = self._normalize_rings(holes, None)
        self.focus_count = focus_count
        # 结算点击会浅拷贝规则，可变状态确保拷贝共用同一批重心。
        self._scatter_state = {
            'focuses': None,
            'layout_key': None,
            'focus_index': None,
            'click_count': 0,
            'last_point': None,
        }

    @property
    def polygon(self) -> tuple:
        """兼容单环读取：返回第一块可点区域的顶点。"""
        return self._rings[0]

    @property
    def rings(self) -> tuple:
        """全部可点区域，任意一块命中即视为落在区内。"""
        return self._rings

    @property
    def holes(self) -> tuple:
        """需要排除的洞，命中任意一个即视为落在区外。"""
        return self._holes

    @classmethod
    def begin_task(cls, task_name: str) -> None:
        """开始新的调度任务并重新计时。"""
        cls._task_context_generation += 1
        cls._active_task_name = str(task_name)
        cls._active_task_started_at = time.monotonic()

    def reset_click_focuses(self) -> None:
        """进入专属任务时重建重心，沿用上一次的布局并小幅偏移。"""
        state = self._scatter_state
        state['click_count'] = 0
        state['last_point'] = None
        state['focuses'] = None
        state['focus_index'] = None

    @classmethod
    def end_task(cls, task_name: str | None = None) -> None:
        """结束当前调度任务。"""
        if (
            task_name is not None
            and cls._active_task_name is not None
            and str(task_name) != cls._active_task_name
        ):
            return
        cls._task_context_generation += 1
        cls._active_task_name = None
        cls._active_task_started_at = None

    def coord(self) -> tuple:
        return self._scatter_point()

    def coord_more(self) -> tuple:
        return self.coord()

    @property
    def center(self) -> tuple:
        x, y, width, height = self.roi_front
        return x + width // 2, y + height // 2

    def move(self, x: int, y: int) -> None:
        origin_x, origin_y, width, height = self.roi_front
        target_x = min(1280, max(0, origin_x + x))
        target_y = min(720, max(0, origin_y + y))
        dx, dy = target_x - origin_x, target_y - origin_y
        self.roi_front = target_x, target_y, width, height
        self._rings = tuple(
            tuple((px + dx, py + dy) for px, py in ring)
            for ring in self._rings
        )
        self._holes = tuple(
            tuple((px + dx, py + dy) for px, py in ring)
            for ring in self._holes
        )
        # 重心是绝对坐标，区域移动后必须重建。
        self._scatter_state['focuses'] = None

    @classmethod
    def _normalize_rings(cls, polygon=None, polygons=None) -> tuple:
        """把 polygon / polygons 归一成环列表；单环与环列表都接受。"""
        raw: list = []
        for source in (polygon, polygons):
            if source is None:
                continue
            points = list(source)
            if not points:
                continue
            first = points[0]
            if cls._is_point(first):
                raw.append(points)
            else:
                raw.extend(points)
        if not raw:
            return ()
        return tuple(cls._normalize_polygon(ring) for ring in raw)

    @staticmethod
    def _is_point(value) -> bool:
        try:
            if len(value) != 2:
                return False
            float(value[0])
            float(value[1])
        except (TypeError, ValueError):
            return False
        return True

    @staticmethod
    def _normalize_polygon(polygon):
        try:
            points = tuple((int(round(x)), int(round(y))) for x, y in polygon)
        except (TypeError, ValueError) as exc:
            raise ValueError('polygon must contain numeric (x, y) points') from exc
        if len(points) < 3 or len(set(points)) < 3:
            raise ValueError('polygon must contain at least three distinct points')
        return points

    @staticmethod
    def _ring_contains(ring, x: float, y: float) -> bool:
        inside = False
        previous_x, previous_y = ring[-1]
        for current_x, current_y in ring:
            if (current_y > y) != (previous_y > y):
                intersect_x = (
                    (previous_x - current_x) * (y - current_y)
                    / (previous_y - current_y)
                    + current_x
                )
                if x < intersect_x:
                    inside = not inside
            previous_x, previous_y = current_x, current_y
        return inside

    def _in_hole(self, x: float, y: float) -> bool:
        return any(
            self._ring_contains(ring, x, y)
            for ring in self._holes
        )

    def _point_in_polygon(self, x: float, y: float) -> bool:
        """落在任一块可点区域内且不落在任何洞里。"""
        return (
            any(self._ring_contains(ring, x, y) for ring in self._rings)
            and not self._in_hole(x, y)
        )

    def _area_point(self) -> tuple[float, float]:
        """在可点面积上均匀取一点（拒绝采样）。"""
        xs = [point[0] for ring in self._rings for point in ring]
        ys = [point[1] for ring in self._rings for point in ring]
        left, right = float(min(xs)), float(max(xs))
        top, bottom = float(min(ys)), float(max(ys))
        for _ in range(4096):
            x = float(np.random.uniform(left, right))
            y = float(np.random.uniform(top, bottom))
            if self._point_in_polygon(x, y):
                return x, y
        for ring in self._rings:
            for x, y in ring:
                if self._point_in_polygon(x, y):
                    return float(x), float(y)
        raise ValueError('RuleScatter polygon contains no sampleable point')

    def _boundary_distance(self, x: float, y: float) -> float:
        """点到所有环边界的最近距离，用来估算团簇该有多大。"""
        best = float('inf')
        for ring in self._rings + self._holes:
            points = np.asarray(ring, dtype=float)
            start = points
            end = np.roll(points, -1, axis=0)
            edge = end - start
            offset = np.asarray([x, y], dtype=float) - start
            length = (edge * edge).sum(axis=1)
            ratio = np.clip((offset * edge).sum(axis=1) / np.maximum(length, 1e-9), 0.0, 1.0)
            projection = start + edge * ratio[:, None]
            distance = np.hypot(*(projection - np.asarray([x, y], dtype=float)).T)
            best = min(best, float(distance.min()))
        return best

    def _focus_radius(self, x: float, y: float) -> float:
        radius = self._RADIUS_TO_BOUNDARY * self._boundary_distance(x, y)
        return float(min(self._MAX_RADIUS, max(self._MIN_RADIUS, radius)))

    def _build_focuses(self) -> list[list[float]]:
        """生成互相分散的重心；已有布局则小幅偏移继承。"""
        key = (self.name, self._rings, self._holes, self.focus_count)
        cached = RuleScatter._layout_cache.get(key)
        if cached and len(cached) == self.focus_count:
            focuses = []
            for x, y in cached:
                drift_x = x + float(np.random.normal(0, self._FOCUS_INHERIT_SIGMA))
                drift_y = y + float(np.random.normal(0, self._FOCUS_INHERIT_SIGMA))
                if not self._point_in_polygon(drift_x, drift_y):
                    drift_x, drift_y = x, y
                focuses.append([drift_x, drift_y, self._focus_radius(drift_x, drift_y)])
            return focuses

        focuses: list[list[float]] = []
        for _ in range(self.focus_count):
            best = None
            best_distance = -1.0
            for _ in range(48):
                candidate = self._area_point()
                distance = min(
                    (math.hypot(candidate[0] - focus[0], candidate[1] - focus[1])
                     for focus in focuses),
                    default=float('inf'),
                )
                if distance > best_distance:
                    best, best_distance = candidate, distance
                if distance >= self._MIN_FOCUS_DISTANCE:
                    break
            focuses.append([best[0], best[1], self._focus_radius(*best)])
        RuleScatter._layout_cache[key] = [(focus[0], focus[1]) for focus in focuses]
        return focuses

    def _ensure_focuses(self) -> list[list[float]]:
        state = self._scatter_state
        if state['focuses'] is None:
            state['focuses'] = self._build_focuses()
        return state['focuses']

    def _drift_focus(self, focus: list[float]) -> None:
        """重心缓慢随机游走，模拟手指长时间停留后的自然偏移。"""
        next_x = focus[0] + float(np.random.normal(0, self._FOCUS_DRIFT_SIGMA))
        next_y = focus[1] + float(np.random.normal(0, self._FOCUS_DRIFT_SIGMA))
        if self._point_in_polygon(next_x, next_y):
            focus[0], focus[1] = next_x, next_y
            focus[2] = self._focus_radius(next_x, next_y)

    def _scatter_point(self) -> tuple:
        focuses = self._ensure_focuses()
        state = self._scatter_state
        if np.random.random() < self._OUTLIER_PROBABILITY:
            # 长尾离群点：人类偶尔直接把手指甩到别处点一下。
            x, y = self._area_point()
            point = (int(round(x)), int(round(y)))
            state['last_point'] = point
            state['click_count'] += 1
            self._record_task_click(point)
            return point

        focus_index = state['focus_index']
        if focus_index is None or focus_index >= len(focuses) \
                or np.random.random() < self._FOCUS_SWITCH_PROBABILITY:
            focus_index = int(np.random.randint(len(focuses)))
            state['focus_index'] = focus_index
        focus = focuses[focus_index]
        focus_x, focus_y, radius = focus[0], focus[1], focus[2]
        sigma = max(1.0, radius * self._SIGMA_RATIO)

        previous = state['last_point']
        if previous is not None and math.hypot(
            previous[0] - focus_x, previous[1] - focus_y
        ) <= self._CONVERGENCE_RADIUS * sigma:
            # 惯性：同一团内连点时先向重心收一半，避免落点整团乱跳。
            center_x = (previous[0] + focus_x) / 2.0
            center_y = (previous[1] + focus_y) / 2.0
        else:
            center_x, center_y = focus_x, focus_y

        for _ in range(96):
            click_x = int(round(float(np.random.normal(center_x, sigma))))
            click_y = int(round(float(np.random.normal(center_y, sigma))))
            if 0 <= click_x < 1280 and 0 <= click_y < 720 \
                    and self._point_in_polygon(click_x, click_y):
                point = (click_x, click_y)
                break
        else:
            fallback_x = int(round(focus_x))
            fallback_y = int(round(focus_y))
            if not self._point_in_polygon(fallback_x, fallback_y):
                fallback_x, fallback_y = self._area_point()
                fallback_x, fallback_y = int(round(fallback_x)), int(round(fallback_y))
            point = (fallback_x, fallback_y)

        self._drift_focus(focus)
        state['last_point'] = point
        state['click_count'] += 1
        self._record_task_click(point)
        return point

