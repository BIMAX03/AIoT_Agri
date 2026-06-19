# AIoT AGRI Pipeline Observatory

Dashboard realtime dành cho kỹ sư debug pipeline: ESP → MQTT → Processing → Gemini AI → Fuzzy → MQTT → ESP → Fan/Pump

## Chạy local

```bash
cd dashboard_for_agri
npm install
npm run dev
```

**Mặc định:** Dashboard dùng mock realtime data để test UI. Mock data không phải từ ESP thật.

## Nối WebSocket thật với Python server

```bash
VITE_PIPELINE_WS_URL="ws://localhost:8000/ws/pipeline" npm run dev
```

Sử dụng WebSocket thật khi debug hệ thống thật để sensor/soil trên dashboard khớp với log của `python_server`.

## Event format

Dashboard nhận event theo định dạng:

```json
{
  "trace_id": "GH-6657881-000124",
  "timestamp": "2026-06-01T16:29:20+07:00",
  "stage": "processing.completed",
  "device_id": "GH-6657881",
  "input": {},
  "output": {},
  "latency_ms": 5,
  "status": "ok"
}
```

## Các stage hỗ trợ

```
telemetry.received      - Nhận dữ liệu từ ESP
mqtt.ingested           - MQTT ingested
processing.completed    - Processing xong
gemini.completed        - Gemini AI xong
gemini.fallback         - Dùng fallback rule
fuzzy.completed         - Fuzzy logic xong
command.published       - Command published
esp.command_applied     - ESP applied
actuator.updated        - Actuator updated
error                   - Error
```
