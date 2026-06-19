# Python Server - AIoT AGRI

Pipeline: ESP → MQTT → Processing → Gemini/Fallback → Fuzzy → Command

## Cài đặt & Chạy

```bash
cd /home/baymax/code/project_1/AIoT_Agri
pip install -r python_server/requirements.txt
export GEMINI_API_KEY="your_api_key_here"
python -m python_server.server
```

Hoặc từ thư mục `python_server`:
```bash
python server.py
```

## API & WebSocket

**REST:**
- `GET /api/mobile/state/<deviceId>` - Lấy trạng thái
- `POST /api/mobile/command/<deviceId>` - Điều khiển
- `POST /api/mobile/mode/<deviceId>` - Đổi mode

**WebSocket:**
- `ws://127.0.0.1:8011/ws/mobile/<deviceId>` - App realtime
- `ws://127.0.0.1:8000/ws/pipeline` - Dashboard debug

**Test:**
```bash
curl http://127.0.0.1:8010/api/mobile/health
curl http://127.0.0.1:8010/api/mobile/state/GH-6657881
```

## Lỗi thường gặp

- `ModuleNotFoundError: python_server` → Chạy từ thư mục gốc
- `No module named 'paho'` → `pip install paho-mqtt`
- Dashboard không nhận dữ liệu → `pip install websockets`

Vì vậy mobile API không trả thẳng toàn bộ trace như `gemini.completed` hoặc `fuzzy.completed`, mà trả câu dễ hiểu để app hiển thị ngay.

## 8. Mobile WebSocket realtime

REST API ở trên dùng để app load trạng thái lần đầu. Khi app đang mở, dùng WebSocket để nhận cập nhật realtime.

Khi chạy server, terminal sẽ có dòng:

```text
Mobile WebSocket: ws://127.0.0.1:8011/ws/mobile/<deviceId>
```

URL cho thiết bị mẫu:

```text
ws://127.0.0.1:8011/ws/mobile/GH-6657881
```

Luồng app mobile nên dùng:

```text
1. GET /api/mobile/state/GH-6657881 để lấy snapshot ban đầu
2. Mở ws://127.0.0.1:8011/ws/mobile/GH-6657881
3. Mỗi khi nhận type = state.updated thì cập nhật UI
```

Khi WebSocket vừa kết nối mà server chưa có telemetry, app sẽ nhận:

```json
{
  "type": "state.not_ready",
  "deviceId": "GH-6657881",
  "message": "Chưa có dữ liệu realtime cho thiết bị này"
}
```

Khi có dữ liệu mới từ ESP, app sẽ nhận:

```json
{
  "type": "state.updated",
  "deviceId": "GH-6657881",
  "timestamp": "2026-06-02T16:05:45.000+07:00",
  "data": {
    "climate": {
      "stressLabel": "Nguy hiểm"
    },
    "ai": {
      "label": "Đang dùng luật an toàn",
      "message": "Không khí đang khô hoặc cây mất nước nhanh, hệ thống đang giảm VPD."
    },
    "actuators": {
      "fanLabel": "Quạt chạy mạnh",
      "pumpLabel": "Bơm đang bật"
    }
  }
}
```

Tư duy thiết kế:

```text
REST      = lấy dữ liệu ban đầu khi mở app
WebSocket = cập nhật màn hình khi dữ liệu mới chạy qua pipeline
```

Mobile WebSocket chỉ gửi state thân thiện cho nông dân, không gửi trace kỹ thuật của dashboard.

## 9. Mobile Command API

App mobile có thể gửi lệnh thủ công qua REST API:

```text
POST http://127.0.0.1:8010/api/mobile/command/<deviceId>
```

Ví dụ bật quạt mức trung bình và bật bơm:

```bash
curl -X POST http://127.0.0.1:8010/api/mobile/command/GH-6657881 \
  -H "Content-Type: application/json" \
  -d '{
    "confirm": true,
    "fanPWM": 160,
    "pump": true
  }'
```

Payload hợp lệ:

```json
{
  "confirm": true,
  "fanPWM": 160,
  "pump": false
}
```

Ý nghĩa:

```text
confirm = true  : bắt buộc, để tránh app bấm nhầm
fanPWM          : số nguyên 0..255
pump            : true/false hoặc ON/OFF
```

Nếu thiếu `confirm=true`, server sẽ từ chối:

```json
{
  "error": "invalid_command",
  "message": "Cần confirm=true trước khi gửi lệnh điều khiển",
  "deviceId": "GH-6657881"
}
```

Response thành công:

```json
{
  "ok": true,
  "deviceId": "GH-6657881",
  "dryRun": true,
  "command": {
    "schema": "greenhouse.command.v1",
    "deviceId": "GH-6657881",
    "fanPWM": 160,
    "pump": true
  },
  "message": "Đã ghi nhận lệnh điều khiển từ app mobile"
}
```

Sau khi command thành công, Mobile WebSocket sẽ gửi `state.updated` để app cập nhật UI ngay.

Lưu ý quan trọng:

```text
Firmware ESP hiện chỉ nhận fanPWM và pump.
Chưa gửi durationSec từ mobile, vì ESP hiện chưa xử lý field này.
Nếu muốn tưới 3 phút / 5 phút, cần làm thêm step firmware + server safety timer.
```

Tư duy an toàn:

```text
Mobile command không được gửi thẳng tùy tiện.
Server phải validate trước:
- thiết bị đã từng gửi telemetry chưa
- payload có confirm=true chưa
- fanPWM có nằm trong 0..255 không
- pump có đúng kiểu true/false hoặc ON/OFF không
```

## 10. Mobile Mode API

Mode giúp tránh việc AI/fuzzy và người dùng cùng điều khiển một lúc.

Các mode hiện có:

```text
auto   : AI/fuzzy tự điều khiển quạt và bơm
manual : app mobile giữ quyền điều khiển, AI chỉ theo dõi
paused : tạm dừng actuator, server gửi lệnh tắt quạt/bơm an toàn
```

Đổi mode:

```bash
curl -X POST http://127.0.0.1:8010/api/mobile/mode/GH-6657881 \
  -H "Content-Type: application/json" \
  -d '{
    "confirm": true,
    "mode": "manual"
  }'
```

Chuyển sang tạm dừng:

```bash
curl -X POST http://127.0.0.1:8010/api/mobile/mode/GH-6657881 \
  -H "Content-Type: application/json" \
  -d '{
    "confirm": true,
    "mode": "paused"
  }'
```

Khi chuyển sang `paused`, server gửi command an toàn:

```json
{
  "schema": "greenhouse.command.v1",
  "deviceId": "GH-6657881",
  "fanPWM": 0,
  "pump": false
}
```

Khi app gửi command thủ công thành công, server tự chuyển thiết bị sang `manual`.

Luồng mode trong pipeline:

```text
Telemetry mới từ ESP
→ Processing
→ AI/Fallback
→ Fuzzy gợi ý command
→ Kiểm tra mode
   ├─ auto   : gửi command fuzzy về ESP
   ├─ manual : không gửi command fuzzy, giữ command từ mobile
   └─ paused : gửi command tắt quạt/bơm
→ Mobile WebSocket gửi state.updated
```

Tư duy thiết kế:

```text
auto   = hệ thống tự chăm sóc
manual = nông dân tạm thời cầm quyền
paused = dừng an toàn khi cần kiểm tra phần cứng/cảm biến
```

Nếu thiết bị đang `paused`, Mobile Command API sẽ từ chối command thủ công cho đến khi đổi sang `manual`.

## 11. Chạy test mobile backend

Backend mobile có test tự động bằng `unittest` chuẩn của Python, không cần cài thêm pytest.

Chạy từ thư mục gốc project:

```bash
cd /home/baymax/code/project_1/AIoT_Agri
python -m unittest python_server.tests.test_mobile_backend -v
```

Bộ test hiện kiểm tra:

```text
mobile_contract.py dịch dữ liệu kỹ thuật sang state dễ hiểu
GET /api/mobile/state trả 404 khi chưa có telemetry
GET /api/mobile/state trả state sau telemetry
POST /api/mobile/command bắt buộc confirm=true
POST /api/mobile/command cập nhật state và chuyển sang manual
manual mode không bị fuzzy command đè bởi telemetry sau đó
paused mode gửi lệnh tắt quạt/bơm và chặn command thủ công
Mobile WebSocket gửi state.not_ready và state.updated
```

Mục tiêu của test:

```text
Trước khi xây app mobile, khóa ổn định API contract.
Nếu sau này sửa backend làm hỏng app mobile, test sẽ báo ngay.
```

### Gemini không chạy, chỉ fallback

Kiểm tra:

```bash
pip install google-genai
echo "$GEMINI_API_KEY"
```

Nếu `GEMINI_API_KEY` rỗng, GeminiAnalyzer sẽ dùng fallback analysis.

## 6. MQTT topic đang dùng

ESP gửi telemetry lên:

```text
greenhouse/<deviceId>/data
```

Python server subscribe:

```text
greenhouse/+/data
```

Python server gửi command về ESP:

```text
greenhouse/<deviceId>/cmd
```

Command JSON gửi về ESP:

```json
{
  "schema": "greenhouse.command.v1",
  "deviceId": "GH-6657881",
  "fanPWM": 167,
  "pump": false
}
```

## 7. Vai trò từng file

```text
processing.py        : nhận/chuẩn hóa telemetry, tính VPD, trend, context
gemini_analysis.py   : Gemini phân tích climate_status, stress, target, strategy
fuzzy_controller.py  : chuyển target/strategy thành fanPWM và pump
server.py            : nối toàn bộ pipeline và publish command về ESP
```

## 8. Lệnh chạy nhanh

Từ thư mục gốc project:

```bash
cd /home/baymax/code/project_1/AIoT_Agri
export GEMINI_API_KEY="your_gemini_api_key_here"
python -m python_server.server
```

Hoặc từ trong thư mục `python_server`:

```bash
cd /home/baymax/code/project_1/AIoT_Agri/python_server
export GEMINI_API_KEY="your_gemini_api_key_here"
python server.py
```

## 9. Chạy dashboard với dữ liệu thật

Mở terminal thứ hai:

```bash
cd /home/baymax/code/project_1/AIoT_Agri/dashboard_for_agri
VITE_PIPELINE_WS_URL="ws://127.0.0.1:8000/ws/pipeline" npm run dev
```

Nếu không truyền `VITE_PIPELINE_WS_URL`, dashboard sẽ dùng mock data để demo UI. Mock data không phải dữ liệu thật từ ESP.
