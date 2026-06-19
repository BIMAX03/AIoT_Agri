from dataclasses import dataclass
from typing import Any, Dict, Optional


@dataclass
class FuzzyConfig:
    """Các ngưỡng thực tế để chỉnh hành vi quạt/bơm mà không phải sửa thuật toán."""

    fan_min_pwm: int = 80
    fan_max_pwm: int = 255
    pump_soil_dry_pct: float = 40.0
    pump_soil_safe_pct: float = 60.0
    max_pump_when_humid_pct: float = 85.0


class FuzzyController:
    """
    Biến target từ GeminiAnalyzer thành lệnh actuator cho ESP.

    Input:
    - context: trạng thái hiện tại từ processing.py
    - analysis: target/strategy từ GeminiAnalyzer

    Output:
    - fanPWM: tốc độ quạt 0..255
    - pump: bật/tắt bơm
    """

    def __init__(self, config: Optional[FuzzyConfig] = None):
        """Khởi tạo controller với bộ ngưỡng mặc định hoặc ngưỡng tự truyền vào."""

        self.config = config or FuzzyConfig()

    def compute(self, context: Dict[str, Any], analysis: Dict[str, Any]) -> Dict[str, Any]:
        """Tính lệnh điều khiển quạt/bơm từ sai lệch môi trường so với target."""

        state = context.get("greenhouse_state") or {}
        trends = context.get("trend_analysis") or {}
        target = analysis.get("target") or {}
        strategy = analysis.get("strategy", "maintain")
        stress = analysis.get("stress_level", "low")

        temp = self._to_float(state.get("temperature"))
        humidity = self._to_float(state.get("humidity"))
        vpd = self._to_float(state.get("vpd"))
        soil = self._to_float(state.get("soil_moisture"))

        target_temp = self._to_float(target.get("temperature"), default=27.0)
        target_humidity = self._to_float(target.get("humidity"), default=70.0)
        target_vpd = self._to_float(target.get("vpd"), default=1.1)

        if temp is None or humidity is None or vpd is None:
            return self._command(0, False, "sensor_unreliable")

        temp_error = temp - target_temp
        humidity_error = target_humidity - humidity
        vpd_error = vpd - target_vpd

        fan_score = 0.0
        pump_score = 0.0

        # VPD cao là cây mất nước nhanh: ưu tiên tăng thông gió và tăng ẩm nếu đất khô.
        fan_score += self._grade(vpd_error, low=0.15, high=0.8) * 120
        pump_score += self._grade(vpd_error, low=0.2, high=0.9) * 0.45

        # Nhiệt cao cần quạt. Nhiệt thấp thì tránh quạt mạnh.
        fan_score += self._grade(temp_error, low=0.8, high=5.0) * 110
        fan_score -= self._grade(-temp_error, low=1.0, high=5.0) * 90

        # Không khí khô hỗ trợ bơm/phun ẩm; không khí quá ẩm thì giảm bơm.
        pump_score += self._grade(humidity_error, low=5.0, high=25.0) * 0.35
        fan_score += self._grade(-humidity_error, low=5.0, high=20.0) * 70

        if trends.get("vpd_trend") == "rising_fast":
            fan_score += 40
            pump_score += 0.15
        if stress in {"high", "critical"}:
            fan_score += 30
            pump_score += 0.1

        if strategy == "increase_ventilation":
            fan_score += 45
        elif strategy == "reduce_vpd":
            fan_score += 35
            pump_score += 0.15
        elif strategy == "increase_humidity":
            pump_score += 0.25
        elif strategy in {"reduce_humidity", "increase_vpd"}:
            fan_score += 60
            pump_score -= 0.5
        elif strategy in {"warm_up", "check_sensors", "maintain"}:
            pump_score -= 0.2

        pump = self._should_pump(soil, humidity, pump_score)
        fan_pwm = self._fan_pwm(fan_score)

        if pump:
            fan_pwm = max(fan_pwm, self.config.fan_min_pwm)

        if strategy == "check_sensors":
            return self._command(0, False, "check_sensors")

        reason = f"strategy={strategy}, stress={stress}, vpd_error={vpd_error:.2f}"
        return self._command(fan_pwm, pump, reason)

    def _should_pump(
        self,
        soil: Optional[float],
        humidity: float,
        pump_score: float,
    ) -> bool:
        """Quyết định bật bơm với ưu tiên an toàn: đất đủ ẩm hoặc không khí quá ẩm thì tắt."""

        if humidity >= self.config.max_pump_when_humid_pct:
            return False
        if soil is not None and soil >= self.config.pump_soil_safe_pct:
            return False
        if soil is not None and soil <= self.config.pump_soil_dry_pct:
            return True

        return pump_score >= 0.6

    def _fan_pwm(self, fan_score: float) -> int:
        """Đổi điểm fuzzy thành PWM quạt, có ngưỡng tối thiểu để quạt khởi động được."""

        pwm = int(round(self._clamp(fan_score, 0, self.config.fan_max_pwm)))

        if 0 < pwm < self.config.fan_min_pwm:
            return self.config.fan_min_pwm

        return pwm

    @staticmethod
    def _grade(value: float, low: float, high: float) -> float:
        """Hàm membership tuyến tính: 0 là chưa cần tác động, 1 là tác động mạnh."""

        if value <= low:
            return 0.0
        if value >= high:
            return 1.0

        return (value - low) / (high - low)

    @staticmethod
    def _command(fan_pwm: int, pump: bool, reason: str) -> Dict[str, Any]:
        """Tạo output thống nhất để server.py publish về ESP."""

        return {
            "fanPWM": fan_pwm,
            "pump": pump,
            "reason": reason,
        }

    @staticmethod
    def _to_float(value: Any, default: Optional[float] = None) -> Optional[float]:
        """Chuyển input sang float; lỗi thì dùng default."""

        if value is None:
            return default

        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _clamp(value: float, min_value: float, max_value: float) -> float:
        """Giới hạn giá trị trong khoảng an toàn."""

        return max(min_value, min(max_value, value))
