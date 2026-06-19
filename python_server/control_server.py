from datetime import datetime
from typing import Any, Dict, Optional

try:
    from python_server.config import ControlServerConfig
    from python_server.dashboard_events import DashboardEventHub
    from python_server.fuzzy_controller import FuzzyController
    from python_server.gemini_analysis import GeminiAnalyzer
    from python_server.mobile_api import MobileAPIService
    from python_server.mobile_contract import build_mobile_state
    from python_server.mobile_events import MobileEventHub
    from python_server.processing import GreenhouseMQTTServer, MQTTConfig, VIETNAM_TZ
except ModuleNotFoundError:
    from config import ControlServerConfig
    from dashboard_events import DashboardEventHub
    from fuzzy_controller import FuzzyController
    from gemini_analysis import GeminiAnalyzer
    from mobile_api import MobileAPIService
    from mobile_contract import build_mobile_state
    from mobile_events import MobileEventHub
    from processing import GreenhouseMQTTServer, MQTTConfig, VIETNAM_TZ


class GreenhouseControlServer(GreenhouseMQTTServer):
    """
    Server trung tâm nối toàn bộ pipeline:

    ESP telemetry -> processing -> GeminiAnalyzer -> FuzzyController -> MQTT command.

    Module này giữ logic điều phối chính. Các phần rìa như HTTP API,
    dashboard WebSocket, mobile WebSocket được tách sang file riêng.
    """

    def __init__(
        self,
        config: Optional[ControlServerConfig] = None,
        analyzer: Optional[GeminiAnalyzer] = None,
        fuzzy: Optional[FuzzyController] = None,
    ):
        """Khởi tạo server cùng hai lớp ra quyết định: Gemini và fuzzy."""

        self.control_config = config or ControlServerConfig(mqtt=MQTTConfig())
        self.analyzer = analyzer or GeminiAnalyzer()
        self.fuzzy = fuzzy or FuzzyController()
        self.latest_analyses: Dict[str, Dict[str, Any]] = {}
        self.latest_commands: Dict[str, Dict[str, Any]] = {}
        self.latest_modes: Dict[str, str] = {}
        self.dashboard = DashboardEventHub(
            host=self.control_config.dashboard_host,
            port=self.control_config.dashboard_port,
        )
        self.mobile_api = MobileAPIService(
            control_server=self,
            host=self.control_config.mobile_api_host,
            port=self.control_config.mobile_api_port,
        )
        self.mobile_events = MobileEventHub(
            control_server=self,
            host=self.control_config.mobile_ws_host,
            port=self.control_config.mobile_ws_port,
        )

        super().__init__(self.control_config.mqtt)

        if self.control_config.dashboard_enabled:
            self.dashboard.start()
        if self.control_config.mobile_api_enabled:
            self.mobile_api.start()
        if self.control_config.mobile_ws_enabled:
            self.mobile_events.start()

    def handle_telemetry(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Xử lý telemetry, tính command và publish về đúng ESP vừa gửi data."""

        report = super().handle_telemetry(data)
        if report is None:
            return None

        device_id = report["deviceId"]
        trace_id = self.build_trace_id(report)
        context = self.get_latest_context(device_id)
        if context is None:
            return report

        self.emit_telemetry_events(data, device_id, trace_id)
        self.dashboard.publish(
            stage="processing.completed",
            device_id=device_id,
            trace_id=trace_id,
            output=context,
            latency_ms=0,
        )

        analysis = self.analyzer.analyze(context)
        self.latest_analyses[device_id] = analysis
        self.dashboard.publish(
            stage="gemini.completed",
            device_id=device_id,
            trace_id=trace_id,
            output=analysis,
            latency_ms=0,
        )

        suggested_command = self.fuzzy.compute(context, analysis)
        self.dashboard.publish(
            stage="fuzzy.completed",
            device_id=device_id,
            trace_id=trace_id,
            output=suggested_command,
            latency_ms=0,
        )

        self._apply_pipeline_command_by_mode(device_id, trace_id, suggested_command, analysis)
        self.mobile_events.publish_state(device_id)

        return report

    def _apply_pipeline_command_by_mode(
        self,
        device_id: str,
        trace_id: str,
        suggested_command: Dict[str, Any],
        analysis: Dict[str, Any],
    ) -> None:
        """Áp dụng command theo mode để AI/fuzzy không đè lệnh thủ công."""

        mode = self.get_device_mode(device_id)
        if mode == "auto":
            self.latest_commands[device_id] = suggested_command
            esp_command = self.send_command(device_id, suggested_command, analysis)
            self.dashboard.publish(
                stage="command.published",
                device_id=device_id,
                trace_id=trace_id,
                output={
                    "topic": self.config.topic_command_template.format(device_id=device_id),
                    "payload": esp_command,
                    "mode": mode,
                },
                latency_ms=0,
            )
            return

        if mode == "paused":
            paused_command = {"fanPWM": 0, "pump": False, "reason": "mode_paused"}
            self.latest_commands[device_id] = paused_command
            esp_command = self.send_command(device_id, paused_command, analysis)
            self.dashboard.publish(
                stage="command.published",
                device_id=device_id,
                trace_id=trace_id,
                output={
                    "topic": self.config.topic_command_template.format(device_id=device_id),
                    "payload": esp_command,
                    "mode": mode,
                },
                latency_ms=0,
            )
            return

        self.dashboard.publish(
            stage="command.skipped",
            device_id=device_id,
            trace_id=trace_id,
            output={
                "mode": mode,
                "reason": "manual_mode_keeps_mobile_command",
                "suggested": suggested_command,
            },
            latency_ms=0,
            status="warning",
        )

    def get_mobile_state(self, device_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Trả state đơn giản cho app mobile: dễ đọc, ít thuật ngữ kỹ thuật."""

        report = self.get_latest_report(device_id)
        context = self.get_latest_context(device_id)
        if report is None or context is None:
            return None

        resolved_device_id = report["deviceId"]
        offline = self.check_device_offline().get(resolved_device_id, False)

        return build_mobile_state(
            report=report,
            context=context,
            analysis=self.latest_analyses.get(resolved_device_id),
            command=self.latest_commands.get(resolved_device_id),
            is_offline=offline,
            mode=self.get_device_mode(resolved_device_id),
        )

    def get_device_mode(self, device_id: str) -> str:
        """Lấy mode hiện tại của thiết bị; mặc định là auto."""

        return self.latest_modes.get(device_id, "auto")

    def apply_mobile_command(self, device_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Validate và gửi lệnh thủ công từ mobile.

        Nguyên tắc an toàn:
        - Chỉ cho điều khiển thiết bị đã từng gửi telemetry.
        - Mọi lệnh đều phải có confirm=true để tránh bấm nhầm.
        - fanPWM phải là số nguyên 0..255.
        - pump chỉ nhận bool hoặc chuỗi ON/OFF.
        """

        report = self.get_latest_report(device_id)
        context = self.get_latest_context(device_id)
        if report is None or context is None:
            raise ValueError("Chưa có dữ liệu realtime cho thiết bị này")

        if self.get_device_mode(device_id) == "paused":
            raise ValueError("Thiết bị đang tạm dừng, hãy chuyển sang thủ công trước khi điều khiển")

        if payload.get("confirm") is not True:
            raise ValueError("Cần confirm=true trước khi gửi lệnh điều khiển")

        has_fan = "fanPWM" in payload
        has_pump = "pump" in payload
        if not has_fan and not has_pump:
            raise ValueError("Lệnh phải có ít nhất fanPWM hoặc pump")

        fan_pwm = self._parse_fan_pwm(payload.get("fanPWM")) if has_fan else None
        pump = self._parse_pump(payload.get("pump")) if has_pump else None

        esp_command = self.build_command(
            device_id=device_id,
            fan_pwm=fan_pwm,
            pump=pump,
        )

        if not self.control_config.dry_run:
            self.publish_command(
                device_id=device_id,
                fan_pwm=fan_pwm,
                pump=pump,
            )

        merged_command = self._merge_manual_command(
            report=report,
            previous=self.latest_commands.get(device_id),
            fan_pwm=fan_pwm,
            pump=pump,
        )
        self.latest_commands[device_id] = merged_command
        self.latest_modes[device_id] = "manual"

        trace_id = f"{device_id}-mobile-{int(datetime.now(VIETNAM_TZ).timestamp() * 1000)}"
        self.dashboard.publish(
            stage="mobile.command_requested",
            device_id=device_id,
            trace_id=trace_id,
            output={
                "topic": self.config.topic_command_template.format(device_id=device_id),
                "payload": esp_command,
                "dryRun": self.control_config.dry_run,
                "mode": "manual",
            },
            latency_ms=0,
        )
        self.mobile_events.publish_state(device_id)

        return {
            "ok": True,
            "deviceId": device_id,
            "dryRun": self.control_config.dry_run,
            "command": esp_command,
            "mode": {
                "value": "manual",
                "label": "Thủ công",
            },
            "message": "Đã ghi nhận lệnh điều khiển từ app mobile",
            "state": self.get_mobile_state(device_id),
        }

    def set_mobile_mode(self, device_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """
        Đổi mode điều khiển từ app mobile.

        Mode:
        - auto: AI/fuzzy tự điều khiển.
        - manual: giữ quyền điều khiển thủ công, AI chỉ theo dõi.
        - paused: tắt actuator an toàn và không cho command thủ công.
        """

        report = self.get_latest_report(device_id)
        context = self.get_latest_context(device_id)
        if report is None or context is None:
            raise ValueError("Chưa có dữ liệu realtime cho thiết bị này")

        if payload.get("confirm") is not True:
            raise ValueError("Cần confirm=true trước khi đổi chế độ")

        mode = str(payload.get("mode") or "").strip().lower()
        if mode not in {"auto", "manual", "paused"}:
            raise ValueError("mode phải là auto, manual hoặc paused")

        self.latest_modes[device_id] = mode

        esp_command = None
        if mode == "paused":
            paused_command = {"fanPWM": 0, "pump": False, "reason": "mode_paused"}
            self.latest_commands[device_id] = paused_command
            analysis = self.latest_analyses.get(device_id, {})
            esp_command = self.send_command(device_id, paused_command, analysis)

        trace_id = f"{device_id}-mode-{int(datetime.now(VIETNAM_TZ).timestamp() * 1000)}"
        self.dashboard.publish(
            stage="mobile.mode_changed",
            device_id=device_id,
            trace_id=trace_id,
            output={
                "mode": mode,
                "command": esp_command,
                "dryRun": self.control_config.dry_run,
            },
            latency_ms=0,
        )
        self.mobile_events.publish_state(device_id)

        return {
            "ok": True,
            "deviceId": device_id,
            "mode": {
                "value": mode,
                "label": self._mode_label(mode),
            },
            "command": esp_command,
            "message": self._mode_message(mode),
            "state": self.get_mobile_state(device_id),
        }

    def emit_telemetry_events(self, data: Dict[str, Any], device_id: str, trace_id: str) -> None:
        """Phát event telemetry raw và actuator state đúng theo ESP vừa báo."""

        self.dashboard.publish(
            stage="telemetry.received",
            device_id=device_id,
            trace_id=trace_id,
            output=data,
            latency_ms=0,
        )
        self.dashboard.publish(
            stage="mqtt.ingested",
            device_id=device_id,
            trace_id=trace_id,
            output={
                "topic": f"greenhouse/{device_id}/data",
                "qos": 0,
            },
            latency_ms=0,
        )

        actuators = data.get("actuators") or {}
        if actuators:
            self.dashboard.publish(
                stage="actuator.updated",
                device_id=device_id,
                trace_id=trace_id,
                output={
                    "fan": bool(actuators.get("fan")),
                    "fanPWM": int(actuators.get("fanPwm") or 0),
                    "pump": bool(actuators.get("pump")),
                },
                latency_ms=0,
            )

    @staticmethod
    def build_trace_id(report: Dict[str, Any]) -> str:
        """Tạo trace_id ổn định từ deviceId và seq telemetry."""

        seq = report.get("seq")
        if seq is None:
            seq = int(datetime.now(VIETNAM_TZ).timestamp() * 1000)

        return f"{report['deviceId']}-{seq}"

    def send_command(
        self,
        device_id: str,
        command: Dict[str, Any],
        analysis: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Chuẩn hóa command fuzzy và gửi về topic greenhouse/<deviceId>/cmd."""

        fan_pwm = self._clamp_pwm(command.get("fanPWM"))
        pump = bool(command.get("pump", False))

        esp_command = self.build_command(
            device_id=device_id,
            fan_pwm=fan_pwm,
            pump=pump,
        )

        if not self.control_config.dry_run:
            self.publish_command(
                device_id=device_id,
                fan_pwm=fan_pwm,
                pump=pump,
            )

        self.print_command_log(device_id, esp_command, command, analysis)
        return esp_command

    def print_command_log(
        self,
        device_id: str,
        esp_command: Dict[str, Any],
        fuzzy_command: Dict[str, Any],
        analysis: Dict[str, Any],
    ) -> None:
        """In log ngắn để biết server vừa ra quyết định gì."""

        print(
            "[CMD] {device} | fanPWM:{fan_pwm} pump:{pump} | "
            "strategy:{strategy} stress:{stress} | reason:{reason}".format(
                device=device_id,
                fan_pwm=esp_command["fanPWM"],
                pump=esp_command["pump"],
                strategy=analysis.get("strategy"),
                stress=analysis.get("stress_level"),
                reason=fuzzy_command.get("reason"),
            )
        )

    @staticmethod
    def _clamp_pwm(value: Any) -> int:
        """Đảm bảo PWM gửi cho ESP luôn nằm trong 0..255."""

        try:
            pwm = int(value)
        except (TypeError, ValueError):
            pwm = 0

        return max(0, min(255, pwm))

    @staticmethod
    def _parse_pump(value: Any) -> bool:
        """Chuẩn hóa pump từ bool hoặc chuỗi ON/OFF thành bool."""

        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            normalized = value.strip().lower()
            if normalized in {"on", "true", "1"}:
                return True
            if normalized in {"off", "false", "0"}:
                return False

        raise ValueError("pump phải là true/false hoặc ON/OFF")

    @staticmethod
    def _parse_fan_pwm(value: Any) -> int:
        """Chuẩn hóa fanPWM cho mobile; sai kiểu thì báo lỗi thay vì tự về 0."""

        try:
            pwm = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError("fanPWM phải là số nguyên từ 0 đến 255") from exc

        if pwm < 0 or pwm > 255:
            raise ValueError("fanPWM phải nằm trong khoảng 0..255")

        return pwm

    @staticmethod
    def _mode_label(mode: str) -> str:
        """Label tiếng Việt cho mode để response mobile dễ dùng."""

        labels = {
            "auto": "Tự động",
            "manual": "Thủ công",
            "paused": "Tạm dừng",
        }
        return labels.get(mode, "Tự động")

    @staticmethod
    def _mode_message(mode: str) -> str:
        """Thông báo ngắn sau khi đổi mode."""

        messages = {
            "auto": "Đã chuyển sang tự động, AI/fuzzy sẽ điều khiển ở telemetry tiếp theo.",
            "manual": "Đã chuyển sang thủ công, app mobile giữ quyền điều khiển.",
            "paused": "Đã tạm dừng và gửi lệnh tắt quạt/bơm an toàn.",
        }
        return messages.get(mode, messages["auto"])

    @staticmethod
    def _merge_manual_command(
        report: Dict[str, Any],
        previous: Optional[Dict[str, Any]],
        fan_pwm: Optional[int],
        pump: Optional[bool],
    ) -> Dict[str, Any]:
        """Gộp lệnh thủ công với trạng thái gần nhất để mobile hiển thị ngay."""

        actuators = report.get("actuators") or {}
        merged = {
            "fanPWM": int(actuators.get("fanPwm") or 0),
            "pump": bool(actuators.get("pump", False)),
            "reason": "manual_mobile",
        }

        if previous:
            merged.update(previous)
            merged["reason"] = "manual_mobile"
        if fan_pwm is not None:
            merged["fanPWM"] = fan_pwm
        if pump is not None:
            merged["pump"] = pump

        return merged
