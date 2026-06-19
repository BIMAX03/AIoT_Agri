from datetime import datetime
from typing import Any, Dict, Optional


def build_mobile_state(
    report: Dict[str, Any],
    context: Dict[str, Any],
    analysis: Optional[Dict[str, Any]] = None,
    command: Optional[Dict[str, Any]] = None,
    is_offline: bool = False,
    mode: str = "auto",
) -> Dict[str, Any]:
    """
    Chuyển dữ liệu kỹ thuật của server thành state dễ hiểu cho app mobile.

    Tư duy hệ thống:
    - Web dashboard cần trace chi tiết để kỹ sư debug.
    - Mobile app cần câu trả lời ngắn: vườn đang ổn không, AI hay fallback,
      quạt/bơm đang làm gì, nông dân cần chú ý điều gì.
    """

    sensors = report.get("sensors") or {}
    actuators = report.get("actuators") or {}
    greenhouse = context.get("greenhouse_state") or {}
    trends = context.get("trend_analysis") or {}
    analysis = analysis or {}
    command = command or {}

    fan_pwm = _int_or_zero(command.get("fanPWM", actuators.get("fanPwm")))
    pump_on = bool(command.get("pump", actuators.get("pump", False)))
    stress = context.get("stress_level") or analysis.get("stress_level") or "unknown"
    ai_route = analysis.get("route") or _infer_ai_route(analysis)

    mode = _normalize_mode(mode)

    return {
        "deviceId": report.get("deviceId") or context.get("device_id") or "UNKNOWN",
        "updatedAt": report.get("receivedAt") or datetime.now().isoformat(timespec="seconds"),
        "connection": {
            "online": not is_offline,
            "label": "Đang kết nối" if not is_offline else "Mất kết nối",
            "rssi": (report.get("health") or {}).get("wifiRssi"),
        },
        "climate": {
            "temperatureC": sensors.get("airTempC", greenhouse.get("temperature")),
            "humidityPct": sensors.get("airHumidityPct", greenhouse.get("humidity")),
            "soilMoisturePct": sensors.get("soilMoisturePct", greenhouse.get("soil_moisture")),
            "vpdKpa": sensors.get("vpdKpa", greenhouse.get("vpd")),
            "stress": stress,
            "stressLabel": _stress_label(stress),
            "trendLabel": _trend_label(trends),
        },
        "ai": {
            "route": ai_route,
            "label": "AI đang hoạt động" if ai_route == "ai" else "Đang dùng luật an toàn",
            "engine": analysis.get("engine") or ("Gemini AI" if ai_route == "ai" else "Rule fallback"),
            "strategy": analysis.get("strategy") or "maintain",
            "confidencePct": _confidence_pct(analysis.get("confidence")),
            "message": _farmer_message(stress, analysis, fan_pwm, pump_on, is_offline),
            "technicalReason": analysis.get("reason"),
        },
        "actuators": {
            "fanOn": fan_pwm > 0,
            "fanPwm": fan_pwm,
            "fanLabel": _fan_label(fan_pwm),
            "pumpOn": pump_on,
            "pumpLabel": "Bơm đang bật" if pump_on else "Bơm đang tắt",
        },
        "mode": {
            "value": mode,
            "label": _mode_label(mode),
            "description": _mode_description(mode),
        },
    }


def _normalize_mode(mode: str) -> str:
    if mode in {"auto", "manual", "paused"}:
        return mode
    return "auto"


def _mode_label(mode: str) -> str:
    labels = {
        "auto": "Tự động",
        "manual": "Thủ công",
        "paused": "Tạm dừng",
    }
    return labels.get(mode, "Tự động")


def _mode_description(mode: str) -> str:
    descriptions = {
        "auto": "AI/fuzzy tự điều khiển quạt và bơm.",
        "manual": "App mobile giữ quyền điều khiển, AI chỉ theo dõi.",
        "paused": "Tạm dừng actuator, quạt và bơm được tắt an toàn.",
    }
    return descriptions.get(mode, descriptions["auto"])


def _infer_ai_route(analysis: Dict[str, Any]) -> str:
    engine = str(analysis.get("engine") or "").lower()
    if "fallback" in engine or "rule" in engine:
        return "fallback"
    return "ai"


def _confidence_pct(value: Any) -> Optional[int]:
    try:
        return round(float(value) * 100)
    except (TypeError, ValueError):
        return None


def _int_or_zero(value: Any) -> int:
    try:
        return max(0, min(255, int(value)))
    except (TypeError, ValueError):
        return 0


def _stress_label(stress: str) -> str:
    labels = {
        "low": "Cây đang ổn",
        "medium": "Cần chú ý",
        "high": "Nguy hiểm",
        "critical": "Rất nguy hiểm",
    }
    return labels.get(stress, "Chưa rõ")


def _trend_label(trends: Dict[str, str]) -> str:
    temp_trend = trends.get("temp_trend")
    vpd_trend = trends.get("vpd_trend")

    if temp_trend in {"rising", "rising_fast"} or vpd_trend in {"rising", "rising_fast"}:
        return "Điều kiện đang nóng/khô hơn"
    if temp_trend in {"falling", "falling_fast"} or vpd_trend in {"falling", "falling_fast"}:
        return "Điều kiện đang dịu lại"
    if temp_trend == "stable" and vpd_trend == "stable":
        return "Điều kiện ổn định"
    return "Đang thu thập thêm dữ liệu"


def _fan_label(fan_pwm: int) -> str:
    if fan_pwm <= 0:
        return "Quạt đang tắt"
    if fan_pwm < 120:
        return "Quạt chạy nhẹ"
    if fan_pwm < 200:
        return "Quạt chạy trung bình"
    return "Quạt chạy mạnh"


def _farmer_message(
    stress: str,
    analysis: Dict[str, Any],
    fan_pwm: int,
    pump_on: bool,
    is_offline: bool,
) -> str:
    if is_offline:
        return "Thiết bị đang mất kết nối, hãy kiểm tra nguồn hoặc Wi-Fi."

    strategy = analysis.get("strategy")
    if strategy == "reduce_vpd":
        return "Không khí đang khô hoặc cây mất nước nhanh, hệ thống đang giảm VPD."
    if strategy == "increase_ventilation":
        return "Nhiệt độ đang cao, hệ thống đang tăng thông gió."
    if strategy == "increase_humidity":
        return "Không khí đang khô, hệ thống sẽ ưu tiên tăng ẩm."
    if strategy == "reduce_humidity":
        return "Độ ẩm đang cao, hệ thống sẽ ưu tiên làm thoáng."
    if strategy == "check_sensors":
        return "Dữ liệu cảm biến chưa đáng tin cậy, hãy kiểm tra cảm biến."
    if strategy == "warm_up":
        return "Nhiệt độ đang thấp, hệ thống sẽ hạn chế làm mát."
    if stress in {"high", "critical"}:
        return "Môi trường đang xấu, hệ thống sẽ ưu tiên bảo vệ cây."
    if pump_on:
        return "Đất hoặc không khí đang khô, hệ thống đang bật bơm."
    if fan_pwm > 0:
        return "Nhiệt hoặc VPD đang cao, hệ thống đang chạy quạt."
    return "Môi trường đang ổn, hệ thống tiếp tục theo dõi."
