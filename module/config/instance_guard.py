# This Python file uses the following encoding: utf-8
# @author handman123
# github https://github.com/runhey
"""跨进程实例看守器。

通过共享 JSON 状态文件协调多个进程的实例执行顺序，确保同一时间
只有一个实例操作模拟器。持有执行权（token）的实例可执行任务，
其他实例排队等待。
"""
import json
import threading
import time
from pathlib import Path
from datetime import datetime

from filelock import FileLock
from module.logger import logger


class _QueueState:
    """共享状态文件的持久化层。

    负责 JSON 文件的原子读写和持有者心跳过期判断。
    文件锁（FileLock）保证跨进程写入安全。

    文件格式:
        {
            "current": "oas1",               # 当前持有执行权的实例名
            "timestamp": "2026-07-08 ...",   # 持有者心跳时间戳
            "queue": ["oas2", "oas3"],       # 等待队列
            "waiter_seen": {"oas2": ...}     # 等待者上次轮询的时间戳
        }
    """

    STATE_FILE = Path.cwd() / "log" / ".queue_state.json"
    WAITER_REFRESH = 15  # 只刷新等待者心跳，不必每次轮询都写文件
    WAITER_TIMEOUT = 60  # 等待者停止轮询后，最多保留队列位置 1 分钟
    STALE_TIMEOUT = 300  # 心跳超时 5 分钟，超过视为持有者崩溃

    def __init__(self, config_name: str):
        """Args:
            config_name: 配置文件名称，如 'oas1'。
        """
        self.config_name = config_name
        self._lock = FileLock(str(self.STATE_FILE) + ".lock", timeout=5)

    def read(self) -> dict:
        """读取状态文件。

        调用方需持有 _lock。仅文件不存在时返回空状态，读取异常交由调度器处理。

        Returns:
            dict: 包含 current、timestamp、queue 的状态字典。
        """
        try:
            with open(self.STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return {"current": None, "timestamp": None, "queue": []}

    def write(self, state: dict) -> None:
        """写入状态文件。调用方需持有 _lock。"""
        self.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.STATE_FILE.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
        tmp.replace(self.STATE_FILE)

    def is_stale(self, state: dict) -> bool:
        """判断持有者心跳是否过期。

        如果 timestamp 距现在超过 STALE_TIMEOUT 秒，认为持有者崩溃。

        Args:
            state: 从 read() 获取的状态字典。

        Returns:
            bool: True 表示心跳过期，可安全接管。
        """
        # 时间戳损坏时交由调度器报错重试，不能假定持有者已退出。
        ts = datetime.fromisoformat(state["timestamp"])
        return (datetime.now() - ts).total_seconds() > self.STALE_TIMEOUT

    def __enter__(self):
        self._lock.acquire()
        try:
            return self.read()
        except Exception:
            self._lock.release()
            raise

    def __exit__(self, *args):
        self._lock.release()


class _Heartbeat:
    """心跳保活线程。

    持有 token 期间定期更新 timestamp，防止被误判崩溃。
    同时监控 token 是否被其他实例抢占（例如被管理员从状态文件强制接管），
    检测到丢失时设置 token_lost 标志通知主线程。
    """

    INTERVAL = 180  # 心跳间隔 3 分钟，小于 STALE_TIMEOUT(5min) 留出缓冲

    def __init__(self, config_name: str, state: _QueueState):
        self._config_name = config_name
        self._state = state
        self._thread: threading.Thread = None
        self._stop_event: threading.Event = None
        self._token_lost = threading.Event()

    @property
    def token_lost(self) -> bool:
        """token 是否被其他实例抢占。"""
        return self._token_lost.is_set()

    def start(self) -> None:
        """启动心跳 daemon 线程。已运行则跳过。"""
        if self._thread and self._thread.is_alive():
            return
        self._token_lost.clear()
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(self._stop_event,), daemon=True)
        self._thread.start()
        logger.info(
            f"[InstanceGuard] Heartbeat started for '{self._config_name}'")

    def stop(self) -> None:
        """停止心跳线程。"""
        if self._stop_event:
            self._stop_event.set()
        self._thread = None
        self._stop_event = None

    def _loop(self, stop_event: threading.Event) -> None:
        """每次启动独立保留停止信号，避免快速交接时旧线程影响新持有者。"""
        while not stop_event.wait(timeout=self.INTERVAL):
            try:
                with self._state._lock:
                    if stop_event.is_set():
                        return
                    state = self._state.read()
                    if state["current"] == self._config_name:
                        state["timestamp"] = datetime.now().isoformat()
                        self._state.write(state)
                    elif self._config_name not in state.get("queue", []):
                        # 不在 current 也不在 queue，说明被强制移除了
                        logger.warning(
                            f"[InstanceGuard] '{self._config_name}' lost token, "
                            f"current holder: {state['current']}")
                        self._token_lost.set()
                        return
            except Exception as e:
                logger.error(f"[InstanceGuard] Heartbeat error: {e}")


class InstanceGuard:
    """跨进程实例看守器。

    通过共享状态文件协调多个实例的执行顺序，确保同一时间只有一个实例
    操作模拟器。集成心跳保活和崩溃检测。

    用法:
        guard = InstanceGuard(config_name)
        if guard.try_acquire():
            # 执行业务逻辑
            guard.release()
    """

    POLL_INTERVAL = 3  # 排队时每 3 秒检查一次执行权

    def __init__(self, config_name: str):
        """Args:
            config_name: 配置文件名称。
        """
        self.config_name = config_name
        self._state = _QueueState(config_name)
        self._heartbeat = _Heartbeat(config_name, self._state)

    @property
    def token_lost(self) -> bool:
        """token 是否被其他实例抢占。"""
        return self._heartbeat.token_lost

    # ==================== 执行权操作 ====================

    def try_acquire(self) -> bool:
        """尝试获取执行权。

        仅当前持有者或空闲时的有效队首可以成功。等待者定期重试以保留位置。
        """
        with self._state._lock:
            state = self._state.read()

            # 自己已是持有者，刷新心跳
            if state["current"] == self.config_name:
                state["timestamp"] = datetime.now().isoformat()
                self._state.write(state)
                self._heartbeat.start()
                logger.info(f"[InstanceGuard] '{self.config_name}' already holds token")
                return True

            # 持有者崩溃，同样按排队顺序交接
            if state["current"] and self._state.is_stale(state):
                logger.warning(
                    f"[InstanceGuard] Holder '{state['current']}' "
                    f"heartbeat stale, releasing token")
                state["current"] = None
                state["timestamp"] = None

            queue = state["queue"]
            seen = state.setdefault("waiter_seen", {})
            now = time.time()
            if state["current"] and self.config_name in queue and self.config_name in seen:
                if 0 <= now - seen[self.config_name] < self._state.WAITER_REFRESH:
                    return False

            # 旧版队列没有时间戳，给其中的等待者一个轮询宽限期。
            for name in queue.copy():
                if not 0 <= now - seen.setdefault(name, now) <= self._state.WAITER_TIMEOUT:
                    queue.remove(name)
                    del seen[name]
                    logger.warning(f"[InstanceGuard] Removed stale waiter '{name}'")

            if state["current"] is None and (not queue or queue[0] == self.config_name):
                if queue:
                    queue.pop(0)
                    del seen[self.config_name]
                state["current"] = self.config_name
                state["timestamp"] = datetime.now().isoformat()
                self._state.write(state)
                logger.info(f"[InstanceGuard] '{self.config_name}' acquired token")
                self._heartbeat.start()
                return True

            if self.config_name not in queue:
                queue.append(self.config_name)
                logger.info(
                    f"[InstanceGuard] '{self.config_name}' waiting, "
                    f"holder: '{state['current']}', queue: {queue}")
            seen[self.config_name] = now
            self._state.write(state)
            return False

    def release(self) -> None:
        """释放执行权。

        清空 current 和 timestamp，停止心跳。
        等待队列中的实例自行获取。
        如果自己不是持有者，静默返回。
        """
        with self._state._lock:
            state = self._state.read()
            if state["current"] != self.config_name:
                return

            self._heartbeat.stop()
            state["current"] = None
            state["timestamp"] = None
            self._state.write(state)
            logger.info(f"[InstanceGuard] '{self.config_name}' released token")

    def should_release(self, pending_task: list, waiting_task: list,
                       idle_threshold_minutes: int = 10) -> bool:
        """判断是否应该在进入空闲前释放执行权。

        条件:
        1. pending_task 为空（当前无待执行任务）
        2. waiting_task 为空，或最早的任务距现在超过 idle_threshold_minutes 分钟

        Args:
            pending_task: 当前到期的任务列表。
            waiting_task: 未来任务列表，按 next_run 升序。
            idle_threshold_minutes: 空闲阈值（分钟）。

        Returns:
            True: 空闲时间足够长，应释放执行权。
            False: 即将有任务，应继续持有。
        """
        if pending_task:
            return False
        if not waiting_task:
            return True

        next_task_time = waiting_task[0].next_run
        idle_seconds = (next_task_time - datetime.now()).total_seconds()
        return idle_seconds > idle_threshold_minutes * 60

    def remove_from_queue(self) -> None:
        """从排队系统中完全移除自己。

        进程停止时调用，防止残留状态导致死锁。
        如果自己是持有者，释放执行权，由活跃的队首自行领取。
        """
        # 即使状态文件暂时不可用，退出后也不能再刷新持有者的心跳。
        self._heartbeat.stop()
        with self._state._lock:
            state = self._state.read()

            if self.config_name in state["queue"]:
                state["queue"].remove(self.config_name)
                state.get("waiter_seen", {}).pop(self.config_name, None)
                logger.info(
                    f"[InstanceGuard] '{self.config_name}' removed from queue")

            if state["current"] == self.config_name:
                state["current"] = None
                state["timestamp"] = None

            self._state.write(state)
