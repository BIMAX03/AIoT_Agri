import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional
from urllib.parse import unquote, urlparse


class MobileAPIService:
    """
    HTTP API tối giản cho app mobile.

    Tư duy hệ thống:
    - Dashboard realtime dùng WebSocket để debug pipeline từng stage.
    - App mobile cần REST API đơn giản để mở app là lấy ngay trạng thái hiện tại.
    - Command/mode đi qua REST để dễ xác nhận, validate và log.
    """

    def __init__(
        self,
        control_server: Any,
        host: str = "127.0.0.1",
        port: int = 8010,
    ):
        """Giữ tham chiếu tới control_server để đọc latest mobile state."""

        self.control_server = control_server
        self.host = host
        self.port = port
        self.httpd: Optional[ThreadingHTTPServer] = None
        self.thread: Optional[threading.Thread] = None

    def start(self) -> None:
        """Chạy HTTP API ở thread riêng để không chặn MQTT loop."""

        if self.thread is not None:
            return

        handler = self._make_handler()
        self.httpd = ThreadingHTTPServer((self.host, self.port), handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        print(f"Mobile API: http://{self.host}:{self.port}/api/mobile/state/<deviceId>")

    def _make_handler(self):
        """Tạo request handler có thể truy cập self.control_server."""

        service = self

        class MobileRequestHandler(BaseHTTPRequestHandler):
            """Xử lý từng HTTP request từ app mobile."""

            def do_GET(self) -> None:
                """Route GET request tới endpoint phù hợp."""

                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/")

                if path == "/api/mobile/health":
                    self._send_json(
                        200,
                        {
                            "ok": True,
                            "service": "aiot-agri-mobile-api",
                        },
                    )
                    return

                prefix = "/api/mobile/state/"
                if path.startswith(prefix):
                    device_id = unquote(path[len(prefix):]).strip()
                    self._handle_mobile_state(device_id)
                    return

                self._send_json(
                    404,
                    {
                        "error": "not_found",
                        "message": "Endpoint không tồn tại",
                    },
                )

            def do_POST(self) -> None:
                """Route POST request; dùng cho lệnh điều khiển và đổi mode."""

                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/")

                command_prefix = "/api/mobile/command/"
                if path.startswith(command_prefix):
                    device_id = unquote(path[len(command_prefix):]).strip()
                    self._handle_mobile_command(device_id)
                    return

                mode_prefix = "/api/mobile/mode/"
                if path.startswith(mode_prefix):
                    device_id = unquote(path[len(mode_prefix):]).strip()
                    self._handle_mobile_mode(device_id)
                    return

                self._send_json(
                    404,
                    {
                        "error": "not_found",
                        "message": "Endpoint không tồn tại",
                    },
                )

            def do_OPTIONS(self) -> None:
                """Cho phép mobile/web dev gọi API khác origin trong lúc phát triển."""

                self.send_response(204)
                self._send_common_headers()
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                """Giảm log mặc định của BaseHTTPRequestHandler cho terminal gọn hơn."""

                print(f"[MobileAPI] {self.address_string()} - {format % args}")

            def _handle_mobile_state(self, device_id: str) -> None:
                """Trả state hiện tại của một thiết bị cho app mobile."""

                if not device_id:
                    self._send_json(
                        400,
                        {
                            "error": "missing_device_id",
                            "message": "Thiếu deviceId trong URL",
                        },
                    )
                    return

                state = service.control_server.get_mobile_state(device_id)
                if state is None:
                    self._send_json(
                        404,
                        {
                            "error": "state_not_ready",
                            "message": "Chưa có dữ liệu realtime cho thiết bị này",
                            "deviceId": device_id,
                        },
                    )
                    return

                self._send_json(200, state)

            def _handle_mobile_command(self, device_id: str) -> None:
                """Nhận lệnh điều khiển từ app mobile."""

                if not device_id:
                    self._send_json(
                        400,
                        {
                            "error": "missing_device_id",
                            "message": "Thiếu deviceId trong URL",
                        },
                    )
                    return

                try:
                    payload = self._read_json_body()
                    result = service.control_server.apply_mobile_command(device_id, payload)
                except ValueError as exc:
                    self._send_json(
                        400,
                        {
                            "error": "invalid_command",
                            "message": str(exc),
                            "deviceId": device_id,
                        },
                    )
                    return

                self._send_json(200, result)

            def _handle_mobile_mode(self, device_id: str) -> None:
                """Đổi chế độ điều khiển cho thiết bị."""

                if not device_id:
                    self._send_json(
                        400,
                        {
                            "error": "missing_device_id",
                            "message": "Thiếu deviceId trong URL",
                        },
                    )
                    return

                try:
                    payload = self._read_json_body()
                    result = service.control_server.set_mobile_mode(device_id, payload)
                except ValueError as exc:
                    self._send_json(
                        400,
                        {
                            "error": "invalid_mode",
                            "message": str(exc),
                            "deviceId": device_id,
                        },
                    )
                    return

                self._send_json(200, result)

            def _read_json_body(self) -> Dict[str, Any]:
                """Đọc JSON body từ request, giới hạn kích thước để an toàn."""

                raw_length = self.headers.get("Content-Length", "0")
                try:
                    content_length = int(raw_length)
                except ValueError as exc:
                    raise ValueError("Content-Length không hợp lệ") from exc

                if content_length <= 0:
                    raise ValueError("Thiếu JSON body")
                if content_length > 2048:
                    raise ValueError("JSON body quá lớn")

                raw_body = self.rfile.read(content_length).decode("utf-8")
                try:
                    payload = json.loads(raw_body)
                except json.JSONDecodeError as exc:
                    raise ValueError("JSON body không hợp lệ") from exc

                if not isinstance(payload, dict):
                    raise ValueError("JSON body phải là object")

                return payload

            def _send_json(self, status_code: int, payload: Dict[str, Any]) -> None:
                """Gửi JSON response, giữ tiếng Việt bằng ensure_ascii=False."""

                body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(status_code)
                self._send_common_headers()
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _send_common_headers(self) -> None:
                """Header dùng chung: CORS mở để app mobile/dev tool gọi được."""

                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")

        return MobileRequestHandler
