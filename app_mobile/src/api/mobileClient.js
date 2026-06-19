import Constants from "expo-constants";

const DEFAULT_DEVICE_ID = "GH-6657881";

function getExpoDevHost() {
  // Khi chạy Expo Go, hostUri thường có dạng "192.168.x.x:8081".
  // Ta lấy phần IP đó để app tự gọi về backend Python trên cùng máy.
  const hostUri =
    Constants.expoConfig?.hostUri ||
    Constants.manifest2?.extra?.expoClient?.hostUri ||
    Constants.manifest?.debuggerHost;

  return hostUri?.split(":")[0] || "";
}

const devHost = getExpoDevHost();

// API_BASE_URL là địa chỉ REST backend Python.
// Ưu tiên env nếu bạn tự cấu hình; nếu không, app tự lấy IP từ Expo QR.
export const API_BASE_URL =
  process.env.EXPO_PUBLIC_MOBILE_API_URL ||
  (devHost ? `http://${devHost}:8010` : "http://127.0.0.1:8010");

// WS_BASE_URL là địa chỉ WebSocket để nhận dữ liệu realtime.
// Android emulator có thể vẫn cần set EXPO_PUBLIC_MOBILE_WS_URL=ws://10.0.2.2:8011.
export const WS_BASE_URL =
  process.env.EXPO_PUBLIC_MOBILE_WS_URL ||
  (devHost ? `ws://${devHost}:8011` : "ws://127.0.0.1:8011");

export const DEVICE_ID =
  process.env.EXPO_PUBLIC_DEVICE_ID || DEFAULT_DEVICE_ID;

function buildUrl(path) {
  return `${API_BASE_URL}${path}`;
}

export async function fetchMobileState(deviceId = DEVICE_ID) {
  const response = await fetch(buildUrl(`/api/mobile/state/${deviceId}`));

  if (!response.ok) {
    throw new Error(`Backend trả về HTTP ${response.status}`);
  }

  return response.json();
}

async function postJson(path, payload) {
  const response = await fetch(buildUrl(path), {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });

  const data = await response.json();

  if (!response.ok) {
    throw new Error(data.message || `Backend trả về HTTP ${response.status}`);
  }

  return data;
}

export function updateMobileMode(deviceId = DEVICE_ID, mode) {
  // Backend bắt buộc confirm=true để tránh đổi mode do bấm nhầm.
  return postJson(`/api/mobile/mode/${deviceId}`, {
    confirm: true,
    mode,
  });
}

export function sendMobileCommand(deviceId = DEVICE_ID, command) {
  // Command thủ công luôn gửi cả fanPWM và pump để trạng thái hiển thị rõ ràng.
  return postJson(`/api/mobile/command/${deviceId}`, {
    confirm: true,
    fanPWM: command.fanPWM,
    pump: command.pump,
  });
}

export function openMobileStateSocket(deviceId = DEVICE_ID, onMessage, onError) {
  const socket = new WebSocket(`${WS_BASE_URL}/ws/mobile/${deviceId}`);

  socket.onmessage = (event) => {
    try {
      onMessage(JSON.parse(event.data));
    } catch (error) {
      onError?.(new Error("Không đọc được dữ liệu realtime từ WebSocket."));
    }
  };

  socket.onerror = () => {
    onError?.(new Error("WebSocket mất kết nối với backend."));
  };

  return socket;
}
