import json
import os
import re
import time
from typing import Any, Dict, Optional

try:
    from google import genai
except ModuleNotFoundError:
    genai = None


CLIMATE_STATUSES = {
    "optimal",
    "hot",
    "cold",
    "dry",
    "humid",
    "hot_and_dry",
    "hot_and_humid",
    "cold_and_humid",
    "sensor_unreliable",
    "unknown",
}
STRESS_LEVELS = {"low", "medium", "high", "critical"}
STRATEGIES = {
    "maintain",
    "reduce_vpd",
    "increase_vpd",
    "increase_ventilation",
    "increase_humidity",
    "reduce_humidity",
    "warm_up",
    "check_sensors",
}
FORBIDDEN_ACTUATOR_KEYS = {"fan", "fanPWM", "fan_pwm", "pump", "relay"}


GEMINI_ANALYSIS_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "properties": {
        "climate_status": {
            "type": "string",
            "enum": sorted(CLIMATE_STATUSES),
        },
        "stress_level": {
            "type": "string",
            "enum": sorted(STRESS_LEVELS),
        },
        "reason": {
            "type": "string",
        },
        "strategy": {
            "type": "string",
            "enum": sorted(STRATEGIES),
        },
        "target": {
            "type": "object",
            "properties": {
                "temperature": {"type": "number"},
                "humidity": {"type": "number"},
                "vpd": {"type": "number"},
            },
            "required": ["temperature", "humidity", "vpd"],
        },
        "confidence": {
            "type": "number",
        },
    },
    "required": [
        "climate_status",
        "stress_level",
        "reason",
        "strategy",
        "target",
        "confidence",
    ],
}


class GeminiAnalyzer:
    """
    Nhận context greenhouse đã được xử lý từ processing.py.

    Class này phân tích trạng thái sinh lý của cây, đánh giá stress,
    đề xuất mục tiêu khí hậu tối ưu và chiến lược cấp cao.

    Không trực tiếp điều khiển actuator.
    Không trả fan/pump/relay.
    FuzzyController sẽ dùng target và strategy để quyết định actuator.
    """

    DEFAULT_MODEL = "gemini-2.5-flash"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: str = DEFAULT_MODEL,
        debug: bool = False,
    ):
        """Khởi tạo Gemini client; nếu thiếu SDK/API key thì analyzer tự dùng fallback."""

        self.api_key = api_key or os.getenv("GEMINI_API_KEY")
        self.model_name = model_name
        self.debug = debug or os.getenv("GEMINI_DEBUG") == "1"
        self.client = None
        self.cooldown_until = 0.0
        self.cooldown_reason = ""

        if genai is None:
            print("[Gemini] Chưa cài google-genai, server sẽ dùng Rule fallback.")
            return

        if not self.api_key:
            print("[Gemini] Chưa có GEMINI_API_KEY, server sẽ dùng Rule fallback.")
            return

        self.client = genai.Client(api_key=self.api_key)
        print(f"[Gemini] Đã cấu hình {self.model_name}.")

    def analyze(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Phân tích context và luôn trả về schema chuẩn cho FuzzyController."""

        fallback = self.fallback_analysis(context)

        if self.client is None:
            return fallback

        if time.time() < self.cooldown_until:
            self._log_debug(
                f"[Gemini] Đang tạm nghỉ do {self.cooldown_reason}, dùng Rule fallback."
            )
            return fallback

        try:
            prompt = self.build_prompt(context)
            response = self.client.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_json_schema": GEMINI_ANALYSIS_SCHEMA,
                    "temperature": 0.2,
                },
            )
            result = self.parse_response(response.text)
            return self.validate_analysis(result, fallback)
        except Exception as exc:
            self._apply_cooldown_if_needed(exc)
            print(f"[Gemini] Gọi AI thất bại, dùng Rule fallback: {self._safe_error(exc)}")
            return fallback

    def build_prompt(self, context: Dict[str, Any]) -> str:
        """Tạo prompt cố định để Gemini chỉ phân tích khí hậu, không ra lệnh actuator."""

        return f"""
You are an expert greenhouse agronomist.

Analyze the greenhouse condition from the provided processed context.

Your job:
1. Identify current climate status.
2. Estimate plant stress level.
3. Explain the main reason.
4. Suggest optimal climate targets.
5. Choose a high-level strategy for the controller.

Rules:
- Return ONLY valid JSON.
- Do NOT output actuator commands.
- Do NOT output fan, fanPWM, fan_pwm, pump, or relay.
- FuzzyController will decide actuator values later.
- Prefer safe, moderate targets suitable for greenhouse crops unless crop/stage is provided.

DATA:
{json.dumps(context, ensure_ascii=False)}
""".strip()

    def parse_response(self, text: str) -> Dict[str, Any]:
        """Parse JSON từ Gemini; có xử lý trường hợp model bọc JSON trong markdown."""

        cleaned = text.strip()

        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.startswith("json"):
                cleaned = cleaned[4:]
            cleaned = cleaned.strip()

        return json.loads(cleaned)

    def validate_analysis(
        self,
        result: Dict[str, Any],
        fallback: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Kiểm tra output có đủ field, đúng kiểu và không chứa lệnh actuator."""

        if not isinstance(result, dict):
            return fallback

        if self._contains_forbidden_key(result):
            return fallback

        target = result.get("target")
        if not isinstance(target, dict):
            return fallback

        required_fields = [
            "climate_status",
            "stress_level",
            "reason",
            "strategy",
            "target",
            "confidence",
        ]
        required_targets = ["temperature", "humidity", "vpd"]

        if any(field not in result for field in required_fields):
            return fallback
        if any(field not in target for field in required_targets):
            return fallback

        try:
            climate_status = str(result["climate_status"])
            stress_level = str(result["stress_level"])
            strategy = str(result["strategy"])

            if climate_status not in CLIMATE_STATUSES:
                return fallback
            if stress_level not in STRESS_LEVELS:
                return fallback
            if strategy not in STRATEGIES:
                return fallback

            validated = {
                "route": "ai",
                "engine": "Gemini AI",
                "climate_status": climate_status,
                "stress_level": stress_level,
                "reason": str(result["reason"]),
                "strategy": strategy,
                "target": {
                    "temperature": self._clamp_float(target["temperature"], 15, 40),
                    "humidity": self._clamp_float(target["humidity"], 30, 95),
                    "vpd": self._clamp_float(target["vpd"], 0.3, 2.5),
                },
                "confidence": self._clamp_float(result["confidence"], 0, 1),
            }
        except (TypeError, ValueError):
            return fallback

        return validated

    def fallback_analysis(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Phân tích dự phòng bằng rule đơn giản khi Gemini không khả dụng."""

        state = context.get("greenhouse_state") or {}
        trends = context.get("trend_analysis") or {}
        health = context.get("health") or {}

        temp = self._to_float(state.get("temperature"))
        humidity = self._to_float(state.get("humidity"))
        vpd = self._to_float(state.get("vpd"))

        if health.get("dhtOk") is False or temp is None or humidity is None or vpd is None:
            return {
                "route": "fallback",
                "engine": "Rule fallback",
                "climate_status": "sensor_unreliable",
                "stress_level": "medium",
                "reason": "Sensor data is missing or DHT reading is unreliable",
                "strategy": "check_sensors",
                "target": {
                    "temperature": 27,
                    "humidity": 70,
                    "vpd": 1.1,
                },
                "confidence": 0.45,
            }

        climate_status = "optimal"
        stress_level = "low"
        reason = "Climate is within the preferred greenhouse range"
        strategy = "maintain"
        target = {
            "temperature": 27,
            "humidity": 70,
            "vpd": 1.1,
        }
        confidence = 0.65

        if vpd >= 2.0 or temp >= 35:
            climate_status = "hot_and_dry" if humidity < 55 else "hot"
            stress_level = "critical"
            reason = "Temperature or VPD is critically high"
            strategy = "reduce_vpd"
            confidence = 0.82
        elif vpd > 1.6:
            climate_status = "hot_and_dry" if temp > 30 or humidity < 55 else "dry"
            stress_level = "high"
            reason = "VPD is above the optimal range"
            strategy = "reduce_vpd"
            confidence = 0.78
        elif temp > 32:
            climate_status = "hot"
            stress_level = "medium"
            reason = "Temperature is above the comfortable range"
            strategy = "increase_ventilation"
            confidence = 0.72
        elif humidity < 50:
            climate_status = "dry"
            stress_level = "medium"
            reason = "Humidity is low and may increase plant water loss"
            strategy = "increase_humidity"
            confidence = 0.72
        elif humidity > 85 or vpd < 0.5:
            climate_status = "humid"
            stress_level = "medium"
            reason = "Humidity is high or VPD is too low"
            strategy = "reduce_humidity"
            target = {
                "temperature": 27,
                "humidity": 72,
                "vpd": 0.9,
            }
            confidence = 0.72
        elif temp < 20:
            climate_status = "cold"
            stress_level = "medium"
            reason = "Temperature is below the preferred greenhouse range"
            strategy = "warm_up"
            target = {
                "temperature": 25,
                "humidity": 70,
                "vpd": 0.9,
            }
            confidence = 0.7

        if trends.get("vpd_trend") == "rising_fast" and stress_level != "critical":
            stress_level = "high"
            reason = f"{reason}; VPD is rising fast"
            strategy = "reduce_vpd"
            confidence = max(confidence, 0.8)

        return {
            "route": "fallback",
            "engine": "Rule fallback",
            "climate_status": climate_status,
            "stress_level": stress_level,
            "reason": reason,
            "strategy": strategy,
            "target": target,
            "confidence": confidence,
        }

    @staticmethod
    def _to_float(value: Any) -> Optional[float]:
        """Chuyển dữ liệu context sang float; lỗi thì trả None."""

        if value is None:
            return None

        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _clamp_float(value: Any, min_value: float, max_value: float) -> float:
        """Ép giá trị số vào khoảng an toàn để output không vượt ngưỡng vô lý."""

        number = float(value)
        return max(min_value, min(max_value, number))

    @classmethod
    def _contains_forbidden_key(cls, value: Any) -> bool:
        """Quét đệ quy để đảm bảo Gemini không lén trả lệnh actuator ở field con."""

        if isinstance(value, dict):
            for key, child in value.items():
                if key in FORBIDDEN_ACTUATOR_KEYS:
                    return True
                if cls._contains_forbidden_key(child):
                    return True
        elif isinstance(value, list):
            return any(cls._contains_forbidden_key(item) for item in value)

        return False

    def _log_debug(self, message: str) -> None:
        """In lỗi debug khi cần theo dõi Gemini/API mà không làm hỏng fallback."""

        if self.debug:
            print(message)

    def _safe_error(self, exc: Exception) -> str:
        """Ẩn API key nếu exception vô tình chứa secret."""

        message = f"{type(exc).__name__}: {exc}"
        if self.api_key:
            message = message.replace(self.api_key, "[hidden-api-key]")
        return message

    def _apply_cooldown_if_needed(self, exc: Exception) -> None:
        """
        Khi Gemini báo hết quota/rate limit, tạm ngưng gọi AI một khoảng thời gian.

        Nếu không có cooldown, ESP gửi telemetry 5 giây/lần sẽ làm server gọi Gemini
        liên tục dù API đã yêu cầu chờ, gây log rối và lãng phí quota.
        """

        message = str(exc)
        is_rate_limited = "RESOURCE_EXHAUSTED" in message or "429" in message
        if not is_rate_limited:
            return

        retry_seconds = self._extract_retry_seconds(message) or 60
        self.cooldown_until = time.time() + retry_seconds
        self.cooldown_reason = f"quota/rate limit trong {retry_seconds}s"

    @staticmethod
    def _extract_retry_seconds(message: str) -> Optional[int]:
        """Đọc retry delay từ lỗi Gemini, ví dụ 'retryDelay': '45s' hoặc 'Please retry in 45.6s'."""

        patterns = [
            r"retryDelay['\"]?:\s*['\"](\d+)s",
            r"retry in (\d+(?:\.\d+)?)s",
        ]

        for pattern in patterns:
            match = re.search(pattern, message, re.IGNORECASE)
            if match:
                return max(1, int(float(match.group(1))))

        return None
