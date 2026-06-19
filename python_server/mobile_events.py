import asyncio
import json
import threading
from datetime import datetime
from typing import Any, Dict, Optional, Set
from urllib.parse import unquote

try:
    from python_server.processing import VIETNAM_TZ
except ModuleNotFoundError:
    from processing import VIETNAM_TZ

try:
    from websockets.asyncio.server import serve
except ModuleNotFoundError:
    serve = None


class MobileEventHub:
    """
    WebSocket realtime cho app mobile.

    Tư duy hệ thống:
    - REST API dùng để app load trạng thái lần đầu.
    - Mobile WebSocket dùng để app đang mở thì nhận cập nhật mới ngay.
    - Event gửi cho mobile là state dễ hiểu, không phải trace kỹ thuật từng stage.
    """

    def __init__(
        self,
        control_server: Any,
        host: str = "127.0.0.1",
        port: int = 8011,
    ):
        """Tạo hub; gọi start() để mở ws://host:port/ws/mobile/<deviceId>."""

        self.control_server = control_server
        self.host = host
        self.port = port
        self.clients_by_device: Dict[str, Set[Any]] = {}
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Chạy WebSocket server ở thread riêng để không chặn MQTT loop."""

        if serve is None:
            print("Mobile WebSocket disabled: cần cài websockets")
            return

        if self.thread is not None:
            return

        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()

    def publish_state(self, device_id: str) -> None:
        """Lấy mobile state mới nhất và gửi tới app đang theo dõi device_id."""

        if self.loop is None:
            return

        state = self.control_server.get_mobile_state(device_id)
        if state is None:
            return

        event = {
            "type": "state.updated",
            "deviceId": device_id,
            "timestamp": datetime.now(VIETNAM_TZ).isoformat(timespec="milliseconds"),
            "data": state,
        }

        asyncio.run_coroutine_threadsafe(self._broadcast(device_id, event), self.loop)

    def _run_loop(self) -> None:
        """Tạo asyncio loop riêng cho mobile WebSocket server."""

        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._start_server())
        self.loop.run_forever()

    async def _start_server(self) -> None:
        """Bind WebSocket server cho mobile."""

        await serve(self._handler, self.host, self.port)
        print(f"Mobile WebSocket: ws://{self.host}:{self.port}/ws/mobile/<deviceId>")

    async def _handler(self, websocket) -> None:
        """Nhận kết nối mobile và gắn client vào đúng deviceId trong URL."""

        device_id = self._device_id_from_path(websocket.request.path)
        if not device_id:
            await websocket.send(
                json.dumps(
                    {
                        "type": "error",
                        "error": "missing_device_id",
                        "message": "URL phải có dạng /ws/mobile/<deviceId>",
                    },
                    ensure_ascii=False,
                )
            )
            await websocket.close()
            return

        self.clients_by_device.setdefault(device_id, set()).add(websocket)
        await self._send_initial_state(websocket, device_id)

        try:
            async for _ in websocket:
                # Hiện tại mobile chỉ nghe realtime. Command đi qua REST API.
                pass
        finally:
            self.clients_by_device.get(device_id, set()).discard(websocket)

    async def _send_initial_state(self, websocket, device_id: str) -> None:
        """Gửi snapshot ngay khi app vừa kết nối, nếu server đã có dữ liệu."""

        state = self.control_server.get_mobile_state(device_id)
        if state is None:
            event = {
                "type": "state.not_ready",
                "deviceId": device_id,
                "message": "Chưa có dữ liệu realtime cho thiết bị này",
            }
        else:
            event = {
                "type": "state.snapshot",
                "deviceId": device_id,
                "timestamp": datetime.now(VIETNAM_TZ).isoformat(timespec="milliseconds"),
                "data": state,
            }

        await websocket.send(json.dumps(event, ensure_ascii=False))

    async def _broadcast(self, device_id: str, event: Dict[str, Any]) -> None:
        """Broadcast state tới client của đúng thiết bị, loại client hỏng."""

        clients = self.clients_by_device.get(device_id)
        if not clients:
            return

        message = json.dumps(event, ensure_ascii=False)
        dead_clients = []

        for client in list(clients):
            try:
                await client.send(message)
            except Exception:
                dead_clients.append(client)

        for client in dead_clients:
            clients.discard(client)

    @staticmethod
    def _device_id_from_path(path: str) -> str:
        """Lấy deviceId từ URL /ws/mobile/<deviceId>."""

        prefix = "/ws/mobile/"
        if not path.startswith(prefix):
            return ""

        return unquote(path[len(prefix):]).strip("/")
