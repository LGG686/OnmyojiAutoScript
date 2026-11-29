# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey
from typing import Iterable

from fastapi import WebSocket, WebSocketDisconnect
from starlette.websockets import WebSocketState


class ScriptWSManager:

    def __init__(self):
        self.active_connections: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        # 等待连接
        await ws.accept()
        if ws not in self.active_connections:
            self.active_connections.append(ws)

    async def disconnect(self, ws: WebSocket):
        # 关闭时移除 ws 对象，重复调用也应安全
        if ws in self.active_connections:
            self.active_connections.remove(ws)
        if ws.client_state == WebSocketState.DISCONNECTED:
            return
        try:
            # 给前端发送最后一次关闭信号
            await ws.close()
        except (RuntimeError, WebSocketDisconnect):
            return
        except Exception:
            return

    async def send_text(self, ws: WebSocket, message: str) -> bool:
        return await self._send(ws, ws.send_text, message)

    async def send_json(self, ws: WebSocket, data: dict) -> bool:
        return await self._send(ws, ws.send_json, data)

    async def broadcast(self, message: str):
        # 广播消息
        await self._broadcast(self.active_connections, lambda connection: connection.send_text(message))

    async def broadcast_state(self, data: dict):
        # 广播自身的状态
        await self._broadcast(self.active_connections, lambda connection: connection.send_json(data))

    async def broadcast_log(self, log: str):
        # 广播日志
        await self._broadcast(self.active_connections, lambda connection: connection.send_text(log))

    async def _send(self, ws: WebSocket, sender, payload) -> bool:
        if ws.client_state == WebSocketState.DISCONNECTED:
            await self.disconnect(ws)
            return False
        try:
            await sender(payload)
            return True
        except (RuntimeError, WebSocketDisconnect):
            await self.disconnect(ws)
            return False
        except Exception:
            await self.disconnect(ws)
            return False

    async def _broadcast(self, connections: Iterable[WebSocket], sender_factory) -> None:
        dead_connections: list[WebSocket] = []
        for connection in list(connections):
            if connection.client_state == WebSocketState.DISCONNECTED:
                dead_connections.append(connection)
                continue
            try:
                await sender_factory(connection)
            except (RuntimeError, WebSocketDisconnect):
                dead_connections.append(connection)
            except Exception:
                dead_connections.append(connection)
        for connection in dead_connections:
            await self.disconnect(connection)


# 跨配置的全局广播组：常驻工具（半自动点击）是全局互斥的，不属于任何脚本配置，
# 而每个 ScriptProcess 只持有自己配置的连接。工具态要推给所有已连接的宿主，需要这一份单例。
#
# Global broadcast group shared across configs: the long-running tool is globally
# exclusive and belongs to no script config, while each ScriptProcess only keeps its
# own config's connections. Tool state must reach every connected host, so it goes
# through this singleton.
#
# 这个组只做广播成员表：握手 accept 与断开 close 仍由 per-config 的 ScriptProcess
# 负责一次，这里不重复 accept / close，避免对同一条 WebSocket 二次握手或二次关闭。
# This group only keeps the broadcast membership list; accept()/close() stay owned
# by the per-config ScriptProcess, so the socket is not accepted/closed twice.
class _GlobalBroadcastGroup(ScriptWSManager):

    async def connect(self, ws: WebSocket):
        if ws not in self.active_connections:
            self.active_connections.append(ws)

    async def disconnect(self, ws: WebSocket):
        if ws in self.active_connections:
            self.active_connections.remove(ws)


global_ws_manager = _GlobalBroadcastGroup()




