import asyncio
import json
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from websockets.asyncio.client import connect

from python_server.mobile_contract import build_mobile_state
from python_server.processing import MQTTConfig
from python_server.server import ControlServerConfig, GreenhouseControlServer


DEVICE_ID = "GH-6657881"


def sample_telemetry(seq=1, temp=33.5, humidity=48, soil=34):
    """Tạo telemetry giống ESP gửi lên MQTT để test pipeline mobile."""

    return {
        "schema": "greenhouse.telemetry.v1",
        "deviceId": DEVICE_ID,
        "seq": seq,
        "uptimeMs": 120000,
        "sensors": {
            "airTempC": temp,
            "airHumidityPct": humidity,
            "soilMoisturePct": soil,
            "soilMoistureRaw": 650,
        },
        "actuators": {
            "fanPwm": 0,
            "fan": False,
            "pump": False,
        },
        "health": {
            "wifiRssi": -55,
            "dhtOk": True,
        },
    }


def make_test_server(api_port=None, ws_port=None):
    """
    Dựng server test không publish MQTT thật.

    dry_run=True giúp test command API mà không điều khiển ESP thật.
    dashboard_enabled=False để test mobile backend độc lập với dashboard web.
    """

    return GreenhouseControlServer(
        ControlServerConfig(
            mqtt=MQTTConfig(),
            dry_run=True,
            dashboard_enabled=False,
            mobile_api_enabled=api_port is not None,
            mobile_api_port=api_port or 0,
            mobile_ws_enabled=ws_port is not None,
            mobile_ws_port=ws_port or 0,
        )
    )


def post_json(url, payload):
    """Gửi POST JSON bằng thư viện chuẩn Python."""

    body = json.dumps(payload).encode("utf-8")
    return json.load(
        urlopen(
            Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        )
    )


class MobileStateContractTest(unittest.TestCase):
    def test_build_mobile_state_translates_technical_data_for_farmer(self):
        """Mobile state phải là dữ liệu dễ hiểu, không bắt app tự dịch fanPWM/VPD."""

        report = {
            "deviceId": DEVICE_ID,
            "receivedAt": "2026-06-02T10:00:00+07:00",
            "sensors": {
                "airTempC": 33.5,
                "airHumidityPct": 48,
                "soilMoisturePct": 34,
                "vpdKpa": 2.69,
            },
            "actuators": {
                "fanPwm": 0,
                "pump": False,
            },
            "health": {
                "wifiRssi": -55,
            },
        }
        context = {
            "stress_level": "high",
            "greenhouse_state": {},
            "trend_analysis": {
                "temp_trend": "rising",
                "vpd_trend": "rising",
            },
        }
        analysis = {
            "route": "fallback",
            "engine": "Rule fallback",
            "strategy": "reduce_vpd",
            "confidence": 0.82,
        }
        command = {
            "fanPWM": 255,
            "pump": True,
        }

        state = build_mobile_state(
            report=report,
            context=context,
            analysis=analysis,
            command=command,
            mode="manual",
        )

        self.assertEqual(state["deviceId"], DEVICE_ID)
        self.assertEqual(state["climate"]["stressLabel"], "Nguy hiểm")
        self.assertEqual(state["ai"]["label"], "Đang dùng luật an toàn")
        self.assertEqual(state["actuators"]["fanLabel"], "Quạt chạy mạnh")
        self.assertEqual(state["actuators"]["pumpLabel"], "Bơm đang bật")
        self.assertEqual(state["mode"]["value"], "manual")


class MobileRestAPITest(unittest.TestCase):
    def test_state_api_returns_not_ready_then_mobile_state(self):
        """REST state API phải trả 404 trước telemetry và 200 sau telemetry."""

        server = make_test_server(api_port=18110)
        time.sleep(0.2)

        with self.assertRaises(HTTPError) as error:
            urlopen(f"http://127.0.0.1:18110/api/mobile/state/{DEVICE_ID}")
        self.assertEqual(error.exception.code, 404)
        error.exception.read()
        error.exception.close()

        server.handle_telemetry(sample_telemetry(seq=10))
        state = json.load(urlopen(f"http://127.0.0.1:18110/api/mobile/state/{DEVICE_ID}"))

        self.assertEqual(state["deviceId"], DEVICE_ID)
        self.assertIn("climate", state)
        self.assertIn("ai", state)
        self.assertIn("actuators", state)

    def test_command_api_validates_confirm_and_updates_state(self):
        """Command API phải cần confirm và command hợp lệ phải cập nhật state."""

        server = make_test_server(api_port=18111)
        time.sleep(0.2)
        server.handle_telemetry(sample_telemetry(seq=11, temp=29, humidity=70, soil=55))

        with self.assertRaises(HTTPError) as error:
            post_json(
                f"http://127.0.0.1:18111/api/mobile/command/{DEVICE_ID}",
                {"fanPWM": 150},
            )
        self.assertEqual(error.exception.code, 400)
        error.exception.read()
        error.exception.close()

        result = post_json(
            f"http://127.0.0.1:18111/api/mobile/command/{DEVICE_ID}",
            {
                "confirm": True,
                "fanPWM": 150,
                "pump": True,
            },
        )

        self.assertTrue(result["ok"])
        self.assertTrue(result["dryRun"])
        self.assertEqual(result["command"]["fanPWM"], 150)
        self.assertTrue(result["command"]["pump"])
        self.assertEqual(result["state"]["mode"]["value"], "manual")
        self.assertEqual(result["state"]["actuators"]["pumpLabel"], "Bơm đang bật")

    def test_mode_api_prevents_auto_from_overriding_manual_command(self):
        """Manual mode phải giữ command mobile khi telemetry mới chạy qua pipeline."""

        server = make_test_server(api_port=18112)
        time.sleep(0.2)
        server.handle_telemetry(sample_telemetry(seq=12, temp=29, humidity=70, soil=55))

        post_json(
            f"http://127.0.0.1:18112/api/mobile/command/{DEVICE_ID}",
            {
                "confirm": True,
                "fanPWM": 180,
                "pump": True,
            },
        )
        server.handle_telemetry(sample_telemetry(seq=13, temp=35, humidity=45, soil=30))
        state = server.get_mobile_state(DEVICE_ID)

        self.assertEqual(state["mode"]["value"], "manual")
        self.assertEqual(state["actuators"]["fanPwm"], 180)
        self.assertTrue(state["actuators"]["pumpOn"])

    def test_paused_mode_turns_off_actuators_and_rejects_command(self):
        """Paused mode phải gửi lệnh tắt an toàn và chặn command thủ công."""

        server = make_test_server(api_port=18113)
        time.sleep(0.2)
        server.handle_telemetry(sample_telemetry(seq=14, temp=29, humidity=70, soil=55))

        result = post_json(
            f"http://127.0.0.1:18113/api/mobile/mode/{DEVICE_ID}",
            {
                "confirm": True,
                "mode": "paused",
            },
        )

        self.assertEqual(result["mode"]["value"], "paused")
        self.assertEqual(result["command"]["fanPWM"], 0)
        self.assertFalse(result["command"]["pump"])

        with self.assertRaises(HTTPError) as error:
            post_json(
                f"http://127.0.0.1:18113/api/mobile/command/{DEVICE_ID}",
                {
                    "confirm": True,
                    "fanPWM": 120,
                },
            )
        self.assertEqual(error.exception.code, 400)
        error.exception.read()
        error.exception.close()


class MobileWebSocketTest(unittest.TestCase):
    def test_mobile_websocket_receives_state_updated(self):
        """WebSocket mobile phải gửi snapshot/not_ready và cập nhật realtime."""

        async def scenario():
            server = make_test_server(api_port=18114, ws_port=18115)
            await asyncio.sleep(0.25)

            async with connect(f"ws://127.0.0.1:18115/ws/mobile/{DEVICE_ID}") as websocket:
                first = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2))
                self.assertEqual(first["type"], "state.not_ready")

                server.handle_telemetry(sample_telemetry(seq=15))
                updated = json.loads(await asyncio.wait_for(websocket.recv(), timeout=2))

                self.assertEqual(updated["type"], "state.updated")
                self.assertEqual(updated["deviceId"], DEVICE_ID)
                self.assertIn("climate", updated["data"])
                self.assertIn("mode", updated["data"])

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
