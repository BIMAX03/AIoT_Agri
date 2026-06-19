import json
import math
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, Optional

try:
    import paho.mqtt.client as mqtt
except ModuleNotFoundError:
    mqtt = None


VIETNAM_TZ = timezone(timedelta(hours=7), name="Asia/Ho_Chi_Minh")
TELEMETRY_SCHEMA = "greenhouse.telemetry.v1"
COMMAND_SCHEMA = "greenhouse.command.v1"


@dataclass
class MQTTConfig:
    """Lưu cấu hình MQTT để server biết broker, port và topic cần lắng nghe."""

    broker: str = "broker.hivemq.com"
    port: int = 1883
    keepalive: int = 60
    topic_data: str = "greenhouse/+/data"
    topic_command_template: str = "greenhouse/{device_id}/cmd"


class SensorCalculator:
    """Tập hợp các hàm tính toán phụ trợ từ dữ liệu cảm biến thô."""

    @staticmethod
    def to_float(value: Any) -> Optional[float]:
        """Chuyển giá trị cảm biến về float; nếu thiếu hoặc sai định dạng thì trả None."""

        if value is None:
            return None

        try:
            number = float(value)
        except (TypeError, ValueError):
            return None

        if math.isnan(number) or math.isinf(number):
            return None

        return number

    @staticmethod
    def calculate_vpd(temp_c: Optional[float], humidity: Optional[float]) -> Optional[float]:
        """Tính VPD (kPa) từ nhiệt độ không khí và độ ẩm tương đối."""

        if temp_c is None or humidity is None:
            return None

        if humidity < 0 or humidity > 100 or temp_c <= -237.3:
            return None

        # SVP là áp suất hơi nước bão hòa. VPD càng cao cây càng dễ mất nước.
        svp = 0.6108 * math.exp((17.27 * temp_c) / (temp_c + 237.3))
        vpd = svp * (1 - humidity / 100.0)

        return round(vpd, 3)


class TrendAnalyzer:
    """Ghi nhớ lịch sử ngắn hạn để nhận biết cảm biến đang tăng, giảm hay ổn định."""

    def __init__(self, max_history: int = 30, min_samples: int = 5):
        """Tạo bộ nhớ vòng cho nhiệt độ, độ ẩm và VPD."""

        self.min_samples = min_samples
        self.temp_history: Deque[float] = deque(maxlen=max_history)
        self.humidity_history: Deque[float] = deque(maxlen=max_history)
        self.vpd_history: Deque[float] = deque(maxlen=max_history)

    def update(
        self,
        temp: Optional[float],
        humidity: Optional[float],
        vpd: Optional[float],
    ) -> None:
        """Thêm mẫu mới vào lịch sử; giá trị None sẽ được bỏ qua."""

        if temp is not None:
            self.temp_history.append(temp)
        if humidity is not None:
            self.humidity_history.append(humidity)
        if vpd is not None:
            self.vpd_history.append(vpd)

    def _trend(
        self,
        values: Deque[float],
        fast_delta: float,
        slow_delta: float,
    ) -> str:
        """So sánh mẫu cũ nhất và mới nhất để trả về xu hướng đơn giản."""

        if len(values) < self.min_samples:
            return "unknown"

        delta = values[-1] - values[0]

        if delta >= fast_delta:
            return "rising_fast"
        if delta >= slow_delta:
            return "rising"
        if delta <= -fast_delta:
            return "falling_fast"
        if delta <= -slow_delta:
            return "falling"

        return "stable"

    def get_trends(self) -> Dict[str, str]:
        """Trả về xu hướng của từng chỉ số để controller/AI có thêm ngữ cảnh."""

        return {
            "temp_trend": self._trend(self.temp_history, fast_delta=2.0, slow_delta=0.5),
            "humidity_trend": self._trend(
                self.humidity_history,
                fast_delta=10.0,
                slow_delta=3.0,
            ),
            "vpd_trend": self._trend(self.vpd_history, fast_delta=0.4, slow_delta=0.1),
        }

    @staticmethod
    def detect_stress(
        temp: Optional[float],
        humidity: Optional[float],
        vpd: Optional[float],
    ) -> str:
        """Đánh giá mức stress của cây dựa trên ngưỡng nhiệt độ, độ ẩm và VPD."""

        stress_score = 0

        if temp is not None and temp > 32:
            stress_score += 1
        if humidity is not None and humidity < 50:
            stress_score += 1
        if vpd is not None and vpd > 1.6:
            stress_score += 2

        if stress_score >= 3:
            return "high"
        if stress_score >= 1:
            return "medium"

        return "low"


class ContextBuilder:
    """Tạo context gọn, rõ nghĩa để controller.py hoặc AI ra quyết định điều khiển."""

    @staticmethod
    def build(report: Dict[str, Any], trends: Dict[str, str]) -> Dict[str, Any]:
        """Biến telemetry report thành ngữ cảnh có cấu trúc cho lớp điều khiển."""

        sensors = report["sensors"]

        return {
            "device_id": report["deviceId"],
            "timestamp": report["receivedAt"],
            "greenhouse_state": {
                "temperature": sensors.get("airTempC"),
                "humidity": sensors.get("airHumidityPct"),
                "vpd": sensors.get("vpdKpa"),
                "soil_moisture": sensors.get("soilMoisturePct"),
                "soil_raw": sensors.get("soilMoistureRaw"),
            },
            "trend_analysis": trends,
            "stress_level": TrendAnalyzer.detect_stress(
                sensors.get("airTempC"),
                sensors.get("airHumidityPct"),
                sensors.get("vpdKpa"),
            ),
            "current_actuators": report["actuators"],
            "health": report["health"],
        }


class GreenhouseMQTTServer:
    """Nhận telemetry từ ESP qua MQTT, xử lý số liệu và cung cấp context cho controller."""

    def __init__(self, config: Optional[MQTTConfig] = None):
        """Khởi tạo MQTT client và các bộ nhớ trạng thái theo từng device."""

        self.config = config or MQTTConfig()
        self.last_seen: Dict[str, float] = {}
        self.trend_analyzers: Dict[str, TrendAnalyzer] = {}
        self.latest_reports: Dict[str, Dict[str, Any]] = {}
        self.latest_contexts: Dict[str, Dict[str, Any]] = {}

        self.client = None
        if mqtt is not None:
            self.client = mqtt.Client()
            self.client.on_connect = self.on_connect
            self.client.on_message = self.on_message

    def on_connect(self, client, userdata, flags, rc) -> None:
        """Callback MQTT khi Python server kết nối broker thành công hoặc thất bại."""

        if rc == 0:
            print("Python server đã kết nối MQTT")
            client.subscribe(self.config.topic_data)
            print(f"Đang lắng nghe topic: {self.config.topic_data}")
        else:
            print(f"Kết nối MQTT thất bại, mã lỗi: {rc}")

    def on_message(self, client, userdata, msg) -> None:
        """Callback MQTT khi nhận message từ ESP."""

        try:
            payload = msg.payload.decode("utf-8")
            data = json.loads(payload)
            report = self.handle_telemetry(data)

            if report is None:
                print("Bỏ qua message sai schema hoặc sai dữ liệu")

        except json.JSONDecodeError:
            print("Payload không phải JSON hợp lệ")
        except Exception as exc:
            print(f"Lỗi xử lý message: {exc}")

    def is_valid_schema(self, data: Dict[str, Any]) -> bool:
        """Kiểm tra đúng schema telemetry để tránh xử lý nhầm loại message."""

        return data.get("schema") == TELEMETRY_SCHEMA

    def handle_telemetry(self, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Chuẩn hóa telemetry, tính VPD, cập nhật trend và trả report cho controller."""

        if not isinstance(data, dict) or not self.is_valid_schema(data):
            return None

        device_id = str(data.get("deviceId") or "UNKNOWN")
        self.last_seen[device_id] = time.time()

        report = self.build_report(data)
        trends = self.get_trend_analyzer(device_id)
        trends.update(
            report["sensors"].get("airTempC"),
            report["sensors"].get("airHumidityPct"),
            report["sensors"].get("vpdKpa"),
        )

        context = ContextBuilder.build(report, trends.get_trends())
        self.latest_reports[device_id] = report
        self.latest_contexts[device_id] = context

        self.print_report(report, context)
        return report

    def build_report(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Tạo report đã làm sạch từ JSON ESP gửi lên."""

        sensors = data.get("sensors") or {}
        actuators = data.get("actuators") or {}
        health = data.get("health") or {}
        dht_ok = bool(health.get("dhtOk", True))

        air_temp = SensorCalculator.to_float(sensors.get("airTempC"))
        air_humidity = SensorCalculator.to_float(sensors.get("airHumidityPct"))
        soil_moisture = SensorCalculator.to_float(sensors.get("soilMoisturePct"))
        soil_raw = SensorCalculator.to_float(sensors.get("soilMoistureRaw"))
        vpd = SensorCalculator.calculate_vpd(air_temp, air_humidity) if dht_ok else None

        return {
            "schema": data.get("schema"),
            "deviceId": str(data.get("deviceId") or "UNKNOWN"),
            "seq": data.get("seq"),
            "uptimeMs": data.get("uptimeMs"),
            "receivedAt": datetime.now(VIETNAM_TZ).isoformat(timespec="seconds"),
            "sensors": {
                "airTempC": air_temp,
                "airHumidityPct": air_humidity,
                "soilMoisturePct": soil_moisture,
                "soilMoistureRaw": soil_raw,
                "vpdKpa": vpd,
            },
            "actuators": dict(actuators),
            "health": dict(health),
        }

    def get_trend_analyzer(self, device_id: str) -> TrendAnalyzer:
        """Lấy bộ phân tích trend riêng cho từng ESP, nếu chưa có thì tạo mới."""

        if device_id not in self.trend_analyzers:
            self.trend_analyzers[device_id] = TrendAnalyzer()

        return self.trend_analyzers[device_id]

    def get_latest_report(self, device_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Trả report mới nhất; nếu không truyền device_id thì lấy device vừa có dữ liệu."""

        if device_id:
            return self.latest_reports.get(device_id)

        if not self.latest_reports:
            return None

        latest_device = max(self.last_seen, key=self.last_seen.get)
        return self.latest_reports.get(latest_device)

    def get_latest_context(self, device_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
        """Trả context mới nhất để controller.py dùng khi tính lệnh quạt/bơm."""

        if device_id:
            return self.latest_contexts.get(device_id)

        if not self.latest_contexts:
            return None

        latest_device = max(self.last_seen, key=self.last_seen.get)
        return self.latest_contexts.get(latest_device)

    def build_command(
        self,
        device_id: str,
        fan_pwm: Optional[int] = None,
        pump: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """Tạo JSON command đúng schema ESP đang nhận."""

        command: Dict[str, Any] = {
            "schema": COMMAND_SCHEMA,
            "deviceId": device_id,
        }

        if fan_pwm is not None:
            command["fanPWM"] = max(0, min(255, int(fan_pwm)))
        if pump is not None:
            command["pump"] = bool(pump)

        return command

    def publish_command(
        self,
        device_id: str,
        fan_pwm: Optional[int] = None,
        pump: Optional[bool] = None,
    ) -> None:
        """Gửi lệnh điều khiển về ESP qua topic greenhouse/<deviceId>/cmd."""

        if self.client is None:
            raise RuntimeError("Cần cài paho-mqtt để gửi lệnh MQTT: pip install paho-mqtt")

        command = self.build_command(device_id=device_id, fan_pwm=fan_pwm, pump=pump)
        topic = self.config.topic_command_template.format(device_id=device_id)
        self.client.publish(topic, json.dumps(command), qos=1)

    def check_device_offline(self, timeout_sec: int = 90) -> Dict[str, bool]:
        """Kiểm tra thiết bị nào quá lâu chưa gửi telemetry và trả về trạng thái offline."""

        now = time.time()
        offline_status: Dict[str, bool] = {}

        for device_id, last_time in self.last_seen.items():
            is_offline = now - last_time > timeout_sec
            offline_status[device_id] = is_offline

            if is_offline:
                print(f"{device_id} có thể OFFLINE")

        return offline_status

    def print_report(self, report: Dict[str, Any], context: Dict[str, Any]) -> None:
        """In tóm tắt report ra terminal để debug nhanh khi server đang chạy."""

        sensors = report["sensors"]
        actuators = report["actuators"]
        health = report["health"]

        print(
            "[{time}] {device} | T:{temp}C H:{humidity}% "
            "VPD:{vpd}kPa Soil:{soil}% raw:{raw} | "
            "Fan:{fan} PWM:{pwm} Pump:{pump} | Stress:{stress} | RSSI:{rssi}".format(
                time=report["receivedAt"],
                device=report["deviceId"],
                temp=self._fmt(sensors.get("airTempC"), 1),
                humidity=self._fmt(sensors.get("airHumidityPct"), 1),
                vpd=self._fmt(sensors.get("vpdKpa"), 3),
                soil=self._fmt(sensors.get("soilMoisturePct"), 1),
                raw=self._fmt(sensors.get("soilMoistureRaw"), 0),
                fan=actuators.get("fan"),
                pwm=actuators.get("fanPwm"),
                pump=actuators.get("pump"),
                stress=context.get("stress_level"),
                rssi=health.get("wifiRssi"),
            )
        )

    @staticmethod
    def _fmt(value: Optional[float], digits: int) -> str:
        """Định dạng số để log gọn; None sẽ hiển thị là N/A."""

        if value is None:
            return "N/A"

        return f"{value:.{digits}f}"

    def run(self) -> None:
        """Kết nối MQTT broker và giữ vòng lặp lắng nghe telemetry."""

        if self.client is None:
            raise RuntimeError("Cần cài paho-mqtt để chạy MQTT server: pip install paho-mqtt")

        self.client.connect(
            self.config.broker,
            self.config.port,
            self.config.keepalive,
        )

        print("Python server đang chạy...")
        self.client.loop_forever()


if __name__ == "__main__":
    server = GreenhouseMQTTServer(MQTTConfig())
    server.run()
