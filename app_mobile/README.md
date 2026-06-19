# AIoT AGRI Mobile - Step 7-8

App realtime cho nông dân xem trạng thái nhà kính và điều khiển thủ công an toàn.

## Luồng hệ thống

1. App gọi `GET /api/mobile/state/<deviceId>` lấy trạng thái ban đầu
2. App mở WebSocket `ws://.../ws/mobile/<deviceId>` nhận realtime
3. UI hiển thị khí hậu, AI recommendation, thiết bị, mode vận hành
4. Người dùng gửi control: `POST /api/mobile/command/<deviceId>`
5. Người dùng đổi mode: `POST /api/mobile/mode/<deviceId>`

## Chạy app

**Bước 1: Chạy backend**
```bash
cd /home/baymax/code/project_1/AIoT_Agri
python -m python_server.server
```

**Bước 2: Chạy app (terminal khác)**
```bash
cd app_mobile
npm install
npm start
```

## Cấu hình địa chỉ backend

Mặc định dùng `127.0.0.1`:
```bash
EXPO_PUBLIC_MOBILE_API_URL=http://127.0.0.1:8010
EXPO_PUBLIC_MOBILE_WS_URL=ws://127.0.0.1:8011
EXPO_PUBLIC_DEVICE_ID=GH-6657881
```

**Trên điện thoại thật** (IP máy tính, ví dụ `192.168.1.20`):
```bash
EXPO_PUBLIC_MOBILE_API_URL=http://192.168.1.20:8010 \
EXPO_PUBLIC_MOBILE_WS_URL=ws://192.168.1.20:8011 \
npm start
```

**Android emulator** (dùng `10.0.2.2`):
```bash
EXPO_PUBLIC_MOBILE_API_URL=http://10.0.2.2:8010 \
EXPO_PUBLIC_MOBILE_WS_URL=ws://10.0.2.2:8011 \
npm start
```

## Điều khiển thủ công

- **Mode:** Tự động / Thủ công / Tạm dừng
- **Quạt:** Tăng/giảm PWM (0-255)
- **Bơm:** Bật/tắt
- **An toàn:** Luôn xác nhận trước khi control. Mode `paused` tắt hết.

Khi gửi command hợp lệ, backend tự chuyển sang `manual mode`.

## File chính

- `App.js` - Màn hình chính
- `src/api/mobileClient.js` - REST/WebSocket endpoints
- `src/hooks/useGreenhouseState.js` - Logic lấy snapshot + realtime
