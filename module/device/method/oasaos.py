# This Python file uses the following encoding: utf-8
"""OAS Android 设备后端：所有设备 I/O 经 OAS Android 宿主本机特权桥完成。

桥监听 127.0.0.1:22301，协议为行分隔 JSON；screencap 元数据行后紧接 BGR888 原始帧。
本模块不 import adb / uiautomator2；serial 使用哨兵值 "oasaos"。

注意：
- 桥输出 BGR888，OAS 的 device.image 约定是 RGB，这里交换红蓝通道。
- 目标游戏必须跑在 App 创建的虚拟屏上；displayId 由 ping 实时获取，不缓存。
- 虚拟屏固定 1280x720 横屏，get_orientation 直接返回 0。
- dump_hierarchy 不可用：uiautomator 只反映主屏，不能用于虚拟屏。
"""
import array
import json
import mmap
import os
import random
import re
import shlex
import socket
import threading
import time
from contextlib import contextmanager

import numpy as np

from module.base.decorator import cached_property, del_cached_property
from module.device.human_swipe import generate_human_swipe_steps
from module.exception import GameNotRunningError, RequestHumanTakeover, ScriptError
from module.logger import logger

OASAOS_DEFAULT_ADDR = '127.0.0.1:22301'
OASAOS_SERIAL = 'oasaos'

# 桥的内建 click 是固定 50ms 的手势并同步等回调；用原地 swipe 表达同一次点击。
# 按压时长采用三角分布 (min, mode, max) 毫秒，避免固定时长的机械节拍。
OASAOS_CLICK_DURATION_TRIANGULAR_MS = (30.0, 55.0, 90.0)

# 共享内存帧通道：抽象 Unix socket，App 侧监听，握手时用 SCM_RIGHTS 交出只读映射 FD。
OASAOS_FRAME_SOCKET = 'com.oas.ghio.frames.v1'
OASAOS_FRAME_MAX_BYTES = 32 * 1024 * 1024
OASAOS_FRAME_MAX_LINE = 4096
OASAOS_FRAME_TIMEOUT = 5
# 通道异常后回退 TCP 的冷却时间，避免每帧都多付一次失败握手。
OASAOS_FRAME_RETRY_SECONDS = 30

# 类级设备锁的获取上限：仅在持锁线程异常卡顿时，把无限等待变成有界错误。
# 取值高于 TCP 通道最坏 2 次 × 60s 重试预算，避免正常慢调用被误判。
OASAOS_LOCK_TIMEOUT = 130.0


class OasaosBridgeError(Exception):
    """特权桥通信异常。"""
    pass


class OasaosFrameError(Exception):
    """共享内存帧通道异常。"""
    pass


class OasaosNoFrame(OasaosFrameError):
    """虚拟屏当前没有可读帧，等价于游戏未运行。"""
    pass


class OasaosSharedFrame:
    """按连接独占的共享内存截图：控制消息走抽象 Unix socket，像素只在本机内存里拷贝。

    服务端每帧先把最新画面拷进映射区再回响应，客户端必须在下一次请求前复制成自有图像，
    否则视图会被下一帧覆盖。映射 FD 由服务端通过 SCM_RIGHTS 交出，只读。

    Connection-owned shared-memory capture: control messages over an abstract Unix socket,
    pixels copied inside the local mapping. The server publishes the latest frame into the
    mapping before replying, so the client must copy before the next request.
    """

    def __init__(self, timeout=OASAOS_FRAME_TIMEOUT):
        self.timeout = timeout
        self.sock = None
        self.mapping = None
        self.capacity = 0
        self.pid = os.getpid()
        self.lock = threading.RLock()

    def close(self) -> None:
        with self.lock:
            sock, self.sock = self.sock, None
            mapping, self.mapping = self.mapping, None
            self.capacity = 0
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
        if mapping is not None:
            try:
                mapping.close()
            except (OSError, BufferError):
                pass

    def _recv_response(self, receive_fd=False) -> dict:
        header = bytearray()
        fds = []
        try:
            while b'\n' not in header:
                if receive_fd:
                    data, ancillary, _, _ = self.sock.recvmsg(
                        OASAOS_FRAME_MAX_LINE, socket.CMSG_SPACE(array.array('i').itemsize))
                    for level, kind, payload in ancillary:
                        if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                            received = array.array('i')
                            received.frombytes(
                                payload[:len(payload) - len(payload) % received.itemsize])
                            fds.extend(received)
                else:
                    data = self.sock.recv(OASAOS_FRAME_MAX_LINE)
                if not data:
                    raise OasaosFrameError('capture channel closed')
                header.extend(data)
                if len(header) > OASAOS_FRAME_MAX_LINE:
                    raise OasaosFrameError('response line too long')
            # 本通道没有像素负载，只允许一个未完成请求，换行后多出的字节属于协议错误。
            line, extra = bytes(header).split(b'\n', 1)
            if extra:
                raise OasaosFrameError('unexpected response bytes')
            response = json.loads(line.decode('utf-8'))
            if not isinstance(response, dict):
                raise OasaosFrameError('invalid response')
            if not response.get('ok'):
                error = str(response.get('error', 'capture failed'))
                if 'no frame available' in error:
                    raise OasaosNoFrame(error)
                raise OasaosFrameError(error)
            if receive_fd:
                if len(fds) != 1 or response.get('version') != 1:
                    raise OasaosFrameError('invalid shared-memory handshake')
                capacity = response.get('capacity')
                if type(capacity) is not int or not 0 < capacity <= OASAOS_FRAME_MAX_BYTES:
                    raise OasaosFrameError('invalid shared-memory capacity')
                self.mapping = mmap.mmap(
                    fds[0], capacity, flags=mmap.MAP_SHARED, prot=mmap.PROT_READ)
                self.capacity = capacity
            return response
        finally:
            for fd in fds:
                os.close(fd)

    def _connect(self) -> None:
        self.close()
        if not hasattr(socket, 'SCM_RIGHTS'):
            raise OasaosFrameError('SCM_RIGHTS unavailable')
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock = sock
        try:
            sock.settimeout(self.timeout)
            # 抽象地址无文件路径，不受 PRoot 路径重写影响。
            sock.connect('\0' + OASAOS_FRAME_SOCKET)
            sock.sendall(b'{"method":"open","version":1}\n')
            self._recv_response(receive_fd=True)
        except (OSError, OasaosFrameError):
            self.close()
            raise

    def capture(self) -> np.ndarray:
        """返回自有、连续的 RGB 图像；断连或改尺寸时在同一次调用内重开一次。"""
        # fork 后不能沿用父进程的请求流，也不能持有父进程可能持有的锁。
        if self.pid != os.getpid():
            self.close()
            self.pid = os.getpid()
            self.lock = threading.RLock()
        with self.lock:
            for attempt in range(2):
                try:
                    if self.sock is None:
                        self._connect()
                    self.sock.sendall(b'{"method":"screencap"}\n')
                    response = self._recv_response()
                    width = response.get('width')
                    height = response.get('height')
                    length = response.get('length')
                    if (type(width) is not int or type(height) is not int
                            or width <= 0 or height <= 0 or response.get('channels') != 3
                            or type(length) is not int or length != width * height * 3
                            or length > self.capacity):
                        raise OasaosFrameError('invalid frame geometry')
                    # 复制同时把桥的 BGR 换成 OAS 约定的 RGB，返回值不保留会被覆盖的视图。
                    return np.ndarray((height, width, 3), dtype=np.uint8,
                                      buffer=self.mapping)[..., ::-1].copy()
                except OasaosNoFrame:
                    raise
                except (OSError, ValueError, OasaosFrameError):
                    self.close()
                    if attempt:
                        raise
            raise OasaosFrameError('capture failed')


class Oasaos:
    _oasaos_sock = None
    _oasaos_req_id = 0
    _oasaos_lock = threading.RLock()
    # 最近一帧实际使用的传输通道，便于日志与调试。
    oasaos_capture_transport = 'tcp'
    # 共享内存通道失败后的下一次协商时间（monotonic）。
    _oasaos_frame_retry_at = 0.0

    # ---------------------------------------------------------------- 协议层

    @cached_property
    def oasaos_addr(self) -> str:
        return os.environ.get('OASAOS_BRIDGE_ADDR', OASAOS_DEFAULT_ADDR)

    @cached_property
    def oasaos_shared_frame(self):
        """共享内存帧通道客户端；桥不支持或平台没有 SCM_RIGHTS 时为 None。"""
        if not hasattr(socket, 'SCM_RIGHTS'):
            return None
        if not self.oasaos_capabilities().get('sharedMemoryScreencap'):
            return None
        logger.info('Oasaos capture transport: shared_memory')
        return OasaosSharedFrame()

    def _oasaos_connect(self) -> socket.socket:
        host, _, port = self.oasaos_addr.partition(':')
        sock = socket.create_connection((host, int(port)), timeout=10)
        sock.settimeout(60)
        return sock

    @classmethod
    @contextmanager
    def _oasaos_locked(cls):
        # RLock 同线程可重入；获取超时即抛错，杜绝事件/工作线程在锁上永久睡眠。
        if not cls._oasaos_lock.acquire(timeout=OASAOS_LOCK_TIMEOUT):
            raise ScriptError(
                f'Oasaos device lock busy after {OASAOS_LOCK_TIMEOUT:.0f}s')
        try:
            yield
        finally:
            cls._oasaos_lock.release()

    def _oasaos_call(self, payload: dict) -> dict:
        with self._oasaos_locked():
            return self._oasaos_call_locked(payload)

    def _oasaos_call_locked(self, payload: dict) -> dict:
        Oasaos._oasaos_req_id += 1
        payload = dict(payload)
        payload['id'] = Oasaos._oasaos_req_id

        last_error = None
        for _ in range(2):
            try:
                sock = Oasaos._oasaos_sock
                if sock is None:
                    sock = Oasaos._oasaos_sock = self._oasaos_connect()
                line = json.dumps(payload, separators=(',', ':')).encode('utf-8') + b'\n'
                sock.sendall(line)
                # 逐字节读响应行：screencap 元数据行后紧跟原始像素，大块读会吞帧
                buf = b''
                while not buf.endswith(b'\n'):
                    data = sock.recv(1)
                    if not data:
                        raise OasaosBridgeError('proxy closed connection')
                    buf += data
                    if len(buf) > 256 * 1024:
                        raise OasaosBridgeError('response line too long')
                return json.loads(buf.decode('utf-8'))
            except (OSError, OasaosBridgeError, json.JSONDecodeError) as e:
                last_error = e
                logger.warning(f'Oasaos bridge error: {e}, reconnecting')
                self._oasaos_close_sock()
        logger.critical(f'Oasaos bridge unreachable: {last_error}')
        raise RequestHumanTakeover

    @staticmethod
    def _oasaos_close_sock() -> None:
        sock = Oasaos._oasaos_sock
        Oasaos._oasaos_sock = None
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass

    def _oasaos_call_ok(self, payload: dict) -> dict:
        resp = self._oasaos_call(payload)
        if not resp.get('ok'):
            raise ScriptError(f'Oasaos bridge error: {resp.get("error", "unknown")}')
        return resp

    def _oasaos_read_exact(self, n: int) -> bytes:
        sock = Oasaos._oasaos_sock
        chunks = []
        while n > 0:
            data = sock.recv(min(1048576, n))
            if not data:
                raise OasaosBridgeError('connection closed mid-frame')
            chunks.append(data)
            n -= len(data)
        return b''.join(chunks)

    # ---------------------------------------------------------------- 截图 / 触控

    def screenshot_oasaos(self) -> np.ndarray:
        with self._oasaos_locked():
            client = self.oasaos_shared_frame
            if client is not None and time.monotonic() >= self._oasaos_frame_retry_at:
                try:
                    image = client.capture()
                    self.oasaos_capture_transport = 'shared_memory'
                    return image
                except OasaosNoFrame as e:
                    # 竖屏切换会重建虚拟屏：新握手的连接可能赶在首帧之前，一次瞬时无帧就被
                    # 判成「游戏未运行」，任务整轮重试又会再重建一次屏，形成失败循环。
                    # 先丢弃连接、按当前帧尺寸重新握手取一次，真的还没帧才继续上抛。
                    old_client = self.__dict__.get('oasaos_shared_frame')
                    if old_client is not None:
                        old_client.close()
                    del_cached_property(self, 'oasaos_shared_frame')
                    retry_client = self.oasaos_shared_frame
                    if retry_client is not None:
                        try:
                            image = retry_client.capture()
                            self.oasaos_capture_transport = 'shared_memory'
                            logger.warning(f'Oasaos 重连取帧成功，忽略一次瞬时无帧: {e}')
                            return image
                        except (OasaosNoFrame, OasaosFrameError, OSError, ValueError) as retry_error:
                            self._oasaos_frame_retry_at = (
                                time.monotonic() + OASAOS_FRAME_RETRY_SECONDS)
                            logger.warning(f'Oasaos 共享内存重连后仍无帧，回退 TCP: {retry_error}')
                            if isinstance(retry_error, OasaosNoFrame):
                                raise GameNotRunningError(f'Oasaos bridge: {retry_error}')
                    else:
                        self._oasaos_frame_retry_at = (
                            time.monotonic() + OASAOS_FRAME_RETRY_SECONDS)
                        logger.warning(f'Oasaos 共享内存不可用，回退 TCP: {e}')
                except (OasaosFrameError, OSError, ValueError) as e:
                    # 通道不可用就回退 TCP，并冷却一段时间再重新协商，避免每帧多付一次失败开销。
                    self._oasaos_frame_retry_at = time.monotonic() + OASAOS_FRAME_RETRY_SECONDS
                    logger.warning(f'Oasaos 共享内存截图不可用，回退 TCP: {e}')
            self.oasaos_capture_transport = 'tcp'
            resp = self._oasaos_call({'method': 'screencap'})
            if not resp.get('ok'):
                error = str(resp.get('error', 'unknown'))
                if 'no frame available' in error:
                    # 虚拟屏上没有游戏窗口时桥不产帧。按「游戏未运行」上抛，
                    # OAS 才会走 Restart 恢复；当作 ScriptError 会直接停机。
                    raise GameNotRunningError(f'Oasaos bridge: {error}')
                raise ScriptError(f'Oasaos bridge error: {error}')
            try:
                raw = self._oasaos_read_exact(int(resp['length']))
            except (OSError, OasaosBridgeError):
                self._oasaos_close_sock()
                raise
        image = np.frombuffer(raw, dtype=np.uint8).reshape(
            int(resp['height']), int(resp['width']), int(resp['channels']))
        if image.shape[2] >= 3:
            image = image[..., 2::-1]
        return np.ascontiguousarray(image)

    def click_oasaos(self, x, y) -> None:
        # 原地 swipe 模拟点击；三角分布按压时长更接近人手点按，且保持在百毫秒内。
        duration = int(round(random.triangular(*OASAOS_CLICK_DURATION_TRIANGULAR_MS)))
        self._oasaos_call_ok({
            'method': 'swipe',
            'x1': int(x), 'y1': int(y), 'x2': int(x), 'y2': int(y),
            'duration': max(1, duration),
        })

    def long_click_oasaos(self, x, y, duration) -> None:
        # 桥没有独立长按端点，等效为原地点击式 swipe；duration 由秒转毫秒。
        # 只向上抖动，避免原本刚好达到长按阈值时被缩短。
        duration = max(0.001, float(duration)) * random.uniform(1.0, 1.06)
        self._oasaos_call_ok({
            'method': 'swipe',
            'x1': int(x), 'y1': int(y), 'x2': int(x), 'y2': int(y),
            'duration': max(1, int(round(duration * 1000))),
        })

    def oasaos_supports_swipe_path(self) -> bool:
        """桥是否支持逐点轨迹（swipe_path）；结果按设备实例缓存一次。"""
        supported = self.__dict__.get('_oasaos_swipe_path_supported')
        if supported is None:
            supported = bool(self.oasaos_capabilities().get('swipePath'))
            self.__dict__['_oasaos_swipe_path_supported'] = supported
            if not supported:
                logger.warning('Oasaos bridge has no swipePath capability, fallback to endpoint swipe')
        return supported

    def swipe_oasaos(self, p1, p2, duration=0.1, hold_duration=None) -> None:
        # 总滑动时长小幅波动，覆盖直接传固定 duration 的调用；下限避免过短。
        duration = max(0.03, float(duration) * random.uniform(0.95, 1.05))
        # press_and_drag 需要起点停顿，但旧桥只暴露一次 swipe；把停顿折进总时长
        total = duration + (float(hold_duration) if hold_duration else 0.0)
        if (tuple(int(v) for v in p1) != tuple(int(v) for v in p2)
                and self.oasaos_supports_swipe_path()):
            steps = generate_human_swipe_steps(p1, p2, duration)
            points = [[int(x), int(y), max(1, int(round(wait * 1000)))]
                      for (x, y), wait in steps]
            self._oasaos_call_ok({
                'method': 'swipe_path',
                'x1': int(p1[0]), 'y1': int(p1[1]),
                'hold': int(round(float(hold_duration or 0.0) * 1000)),
                'points': points,
            })
            return
        self._oasaos_call_ok({
            'method': 'swipe',
            'x1': int(p1[0]), 'y1': int(p1[1]),
            'x2': int(p2[0]), 'y2': int(p2[1]),
            'duration': int(total * 1000),
        })

    # ---------------------------------------------------------------- shell / 状态

    def oasaos_shell(self, cmd: str, timeout: float = 30) -> dict:
        return self._oasaos_call({'method': 'shell', 'cmd': cmd, 'timeout': timeout})

    def oasaos_shell_output(self, cmd: str, timeout: float = 30) -> str:
        resp = self.oasaos_shell(cmd, timeout)
        if not resp.get('ok') or resp.get('code', 0) != 0:
            raise ScriptError(
                f'Oasaos shell failed: {cmd!r}: {str(resp.get("stderr", ""))[:200]}')
        return resp.get('stdout', '')

    def oasaos_ping(self) -> dict:
        return self._oasaos_call_ok({'method': 'ping'})

    def oasaos_capabilities(self) -> dict:
        return self.oasaos_ping().get('capabilities', {}) or {}

    @property
    def oasaos_display_id(self) -> int:
        display_id = self.oasaos_ping().get('displayId')
        if not isinstance(display_id, int) or display_id < 1:
            raise ScriptError(f'Oasaos virtual display not ready: {display_id!r}')
        return display_id

    # ---------------------------------------------------------------- 虚拟屏尺寸

    def oasaos_set_display_size(self, width: int, height: int) -> int:
        """临时改虚拟屏尺寸，返回重建后的 displayId。

        竖屏任务（如大神签到）用 720x1280 让截图与竖屏模板坐标一致；用完必须调回横屏。
        App 侧 setResolution 会重建屏，displayId 随之变化，调用方不能用缓存的旧 ID。
        """
        resp = self._oasaos_call_ok({
            'method': 'set_display_size', 'width': int(width), 'height': int(height),
        })
        display_id = resp.get('displayId')
        if not isinstance(display_id, int) or display_id < 1:
            raise ScriptError(f'Oasaos resize failed: no display after {width}x{height}')
        # 重建后帧尺寸变化，旧共享内存映射容量不匹配；丢弃让下次截图按新尺寸重握手。
        old_client = self.__dict__.get('oasaos_shared_frame')
        if old_client is not None:
            old_client.close()
        del_cached_property(self, 'oasaos_shared_frame')
        self._oasaos_frame_retry_at = 0
        logger.attr('Oasaos display size', f'{width}x{height}@{display_id}')
        return display_id

    # ---------------------------------------------------------------- App 控制

    def detect_package_oasaos(self) -> str:
        """自动检测设备上的阴阳师游戏包。带渠道后缀的具体包名优先于裸 com.netease.onmyoji。"""
        resp = self.oasaos_shell('pm list packages', timeout=15)
        packages = re.findall(r'package:([^\s]+)', resp.get('stdout', ''))
        games = sorted(
            (pkg for pkg in packages if 'onmyoji' in pkg.lower()),
            key=len,
            reverse=True,
        )
        if not games:
            raise RequestHumanTakeover(
                '未检测到阴阳师游戏包，请在配置里手动填写 package_name')
        logger.attr('PackageName (auto)', games[0])
        return games[0]

    def oasaos_resolve_activity(self, package: str) -> str:
        """解析 launcher Activity，返回 pkg/activity 形式。"""
        out = self.oasaos_shell_output(
            f'cmd package resolve-activity --brief {shlex.quote(package)}', timeout=15)
        for line in reversed(out.strip().splitlines()):
            line = line.strip()
            if '/' in line and not line.startswith('Error'):
                return line
        out = self.oasaos_shell_output(
            f'dumpsys package {shlex.quote(package)}', timeout=30)
        match = re.search(
            r'android\.intent\.action\.MAIN:\s+\w+\s+([\w.$/]+)\s+filter \w+\s+'
            r'.*?Category: "android\.intent\.category\.LAUNCHER"', out, re.S)
        if match:
            component = match.group(1)
            if '/' not in component:
                component = f'{package}/{component}'
            return component
        raise ScriptError(f'No launcher activity found for {package}')

    def app_start_oasaos(self, package_name=None) -> bool:
        package = package_name or self.package
        display_id = self.oasaos_display_id
        caps = self.oasaos_capabilities()
        if caps.get('nativeGameResolution'):
            try:
                self._oasaos_call_ok({
                    'method': 'app_prepare', 'package': package, 'displayId': display_id,
                })
            except ScriptError as e:
                # 竖屏任务（大神签到）异常退出会把虚拟屏留在 720x1280，
                # 横屏游戏的 app_prepare 硬性要求 1280x720，先恢复横屏再重试。
                if 'requires 1280x720' not in str(e):
                    raise
                logger.warning(f'虚拟屏非 1280x720，恢复横屏后重试 app_prepare: {e}')
                display_id = self.oasaos_set_display_size(1280, 720)
                self._oasaos_call_ok({
                    'method': 'app_prepare', 'package': package, 'displayId': display_id,
                })
        component = self.oasaos_resolve_activity(package)
        # -W 等启动完成再返回。窗口没建好就 app_focus 会回 no ready target window，
        # 而 am start 立即返回时窗口往往还在创建中。
        out = self.oasaos_shell_output(
            f'am start -W --display {display_id} -n {shlex.quote(component)}', timeout=60)
        if 'Error' in out:
            raise ScriptError(f'Oasaos app start failed: {out.strip()[:200]}')
        if caps.get('appFocus'):
            self._oasaos_call_ok({
                'method': 'app_focus', 'package': package, 'displayId': display_id,
            })
        return True

    def app_start_portrait_oasaos(self, package_name, display_id=None) -> bool:
        """把竖屏应用启动到副屏，跳过只服务 1280x720 原生游戏渲染的 app_prepare。

        与 app_start_oasaos 的区别：不调 app_prepare（它硬性要求 1280x720），
        displayId 由调用方在切完竖屏尺寸后传入，避免用重建前的旧 ID。
        """
        package = package_name
        display_id = display_id or self.oasaos_display_id
        component = self.oasaos_resolve_activity(package)
        out = self.oasaos_shell_output(
            f'am start -W --display {display_id} -n {shlex.quote(component)}', timeout=60)
        if 'Error' in out:
            raise ScriptError(f'Oasaos portrait app start failed: {out.strip()[:200]}')
        if self.oasaos_capabilities().get('appFocus'):
            self._oasaos_call_ok({
                'method': 'app_focus', 'package': package, 'displayId': display_id,
            })
        return True

    def app_stop_oasaos(self, package_name=None) -> None:
        package = package_name or self.package
        self.oasaos_shell_output(f'am force-stop {shlex.quote(package)}')

    def app_is_alive_oasaos(self, package_name=None) -> bool:
        package = package_name or self.package
        resp = self.oasaos_shell(f'pidof {shlex.quote(package)}', timeout=10)
        return bool(resp.get('ok') and resp.get('stdout', '').strip())

    def app_current_oasaos(self, timeout: float = 30) -> str:
        out = self.oasaos_shell_output(
            'dumpsys window displays | grep -E "Display|mCurrentFocus|mFocusedApp"',
            timeout=timeout)
        display_id = self.oasaos_display_id
        for block in re.split(r'\n\s*(?=Display)', out):
            if not re.search(r'(?:displayId|mDisplayId)=%d\b' % display_id, block):
                continue
            match = re.search(r'mCurrentFocus=Window\{[^}]*?\s([\w.$]+)/', block)
            if not match:
                match = re.search(
                    r'mFocusedApp=.*?ActivityRecord\{[^}]*?\s([\w.$]+)/', block)
            current = match.group(1) if match else ''
            logger.attr('App current (oasaos)', current)
            return current
        logger.attr('App current (oasaos)', '')
        return ''

    def app_current_component_oasaos(self, timeout: float = 30) -> str:
        """返回虚拟屏前台完整组件 `包名/Activity`；取不到返回空串。

        :meth:`app_current_oasaos` 只回包名，这里保留 Activity，供不靠图像匹配判定
        第三方分享页（如微信选择会话界面）使用。
        """
        out = self.oasaos_shell_output(
            'dumpsys window displays | grep -E "Display|mCurrentFocus|mFocusedApp"',
            timeout=timeout)
        display_id = self.oasaos_display_id
        for block in re.split(r'\n\s*(?=Display)', out):
            if not re.search(r'(?:displayId|mDisplayId)=%d\b' % display_id, block):
                continue
            match = re.search(
                r'mCurrentFocus=Window\{[^}]*?\s([\w.$]+)/([\w.$]+)', block)
            if not match:
                match = re.search(
                    r'mFocusedApp=.*?ActivityRecord\{[^}]*?\s([\w.$]+)/([\w.$]+)', block)
            if match:
                component = f'{match.group(1)}/{match.group(2)}'
                logger.attr('App current component (oasaos)', component)
                return component
        logger.attr('App current component (oasaos)', '')
        return ''

    # ---------------------------------------------------------------- 兼容钩子

    def get_orientation(self):
        if getattr(self, 'serial', None) == OASAOS_SERIAL:
            self.orientation = 0
            return 0
        return super().get_orientation()

    def dump_hierarchy_oasaos(self):
        raise ScriptError('Android 虚拟屏不支持 uiautomator 层级树，请使用截图识别')
