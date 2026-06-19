#include <Arduino.h>
#include <ESP8266WiFi.h>
#include <PubSubClient.h>
#include <DHT.h>
#include <ArduinoJson.h>

// ======================================================
//  ESP8266 GREENHOUSE NODE
// ------------------------------------------------------
//  Vai trò của ESP:
//  1. Đọc cảm biến: DHT22 + độ ẩm đất
//  2. Gửi telemetry lên MQTT cho python_server
//  3. Nhận lệnh điều khiển từ python_server
//  4. Thực thi actuator: quạt + bơm
//
//  Lưu ý kiến trúc:
//  - ESP KHÔNG tự ra quyết định điều khiển chính.
//  - Python server là bộ não trung tâm: phân tích dữ liệu, fuzzy logic,
//    sau đó gửi lệnh về ESP qua MQTT.
// ======================================================

// ======================================================
// 1. CẤU HÌNH WIFI
// ======================================================
const char* WIFI_SSID     = "Ari";
const char* WIFI_PASSWORD = "11223344";

// ======================================================
// 2. CẤU HÌNH MQTT
// ======================================================
const char* MQTT_SERVER = "broker.hivemq.com";
const int   MQTT_PORT   = 1883;

// Kích thước buffer MQTT. JSON telemetry có nhiều field nên để 768 cho an toàn.
const int MQTT_BUFFER_SIZE = 768;

// Chu kỳ thử kết nối lại
const unsigned long WIFI_RETRY_INTERVAL_MS = 10000;
const unsigned long MQTT_RETRY_INTERVAL_MS = 10000;

// Nếu quá lâu không nhận lệnh mới từ python_server thì tắt actuator để an toàn.
const unsigned long COMMAND_TIMEOUT_MS = 60000;

// Gửi dữ liệu lên server mỗi 30 giây.
const unsigned long TELEMETRY_INTERVAL_MS = 30000;

// ======================================================
// 3. CẤU HÌNH CẢM BIẾN
// ======================================================
#define DHTPIN  D4
#define DHTTYPE DHT22
DHT dht(DHTPIN, DHTTYPE);

#define SOIL_MOISTURE_PIN A0

// Hiệu chỉnh cảm biến độ ẩm đất theo thực tế.
// Đất khô thường cho raw cao, đất ướt thường cho raw thấp.
const int SOIL_DRY_RAW = 920;  // raw khi đất khô  -> 0%
const int SOIL_WET_RAW = 320;  // raw khi đất ướt -> 100%

const int SOIL_READ_SAMPLES = 8;      // số lần đọc A0 để lấy trung bình
const int MOVING_AVG_SIZE   = 5;      // số mẫu dùng để lọc trung bình trượt
const unsigned long SENSOR_READ_INTERVAL_MS = 2000;

// ======================================================
// 4. CẤU HÌNH CHÂN L298N
// ------------------------------------------------------
// Kênh A: quạt
// Kênh B: bơm
// ======================================================
const int FAN_ENA = D5;  // GPIO14 - ENA
const int FAN_IN1 = D1;  // GPIO5  - IN1
const int FAN_IN2 = D2;  // GPIO4  - IN2

const int PUMP_ENB = D7; // GPIO13 - ENB
const int PUMP_IN3 = D6; // GPIO12 - IN3
const int PUMP_IN4 = D8; // GPIO15 - IN4

// Giới hạn PWM actuator
const int FAN_PWM_MAX       = 255;
const int FAN_MIN_START_PWM = 80;   // giúp quạt có đủ lực khởi động
const int PUMP_PWM_ON       = 255;

// Bảo vệ bơm: không cho bơm chạy quá lâu liên tục.
const unsigned long PUMP_MAX_RUN_MS = 100000;

// ======================================================
// 5. BIẾN TOÀN CỤC
// ======================================================
WiFiClient espClient;
PubSubClient mqttClient(espClient);

String deviceId;
String topicData;
String topicCmd;
String topicStatus;

// Trạng thái actuator
int  fanPWM = 0;
bool pumpRunning = false;
unsigned long pumpStartedAt = 0;

// Bộ đếm telemetry
unsigned long telemetrySeq = 0;

// Mốc thời gian
unsigned long lastWiFiTry      = 0;
unsigned long lastMQTTTry      = 0;
unsigned long lastDHTRead      = 0;
unsigned long lastSoilRead     = 0;
unsigned long lastTelemetryAt  = 0;
unsigned long lastCommandAt    = 0;

// Buffer DHT22
float tempBuf[MOVING_AVG_SIZE] = {0};
float humBuf[MOVING_AVG_SIZE]  = {0};
int dhtBufIndex = 0;
int dhtBufCount = 0;
float avgTemp = 0;
float avgHum  = 0;
bool dhtReady = false;

// Buffer độ ẩm đất
float soilBuf[MOVING_AVG_SIZE] = {0};
int soilBufIndex = 0;
int soilBufCount = 0;
float avgSoilMoisture = 0;
bool soilReady = false;
int lastSoilRaw = 0;

// ======================================================
// 6. KHAI BÁO HÀM
// ======================================================
void setupDeviceIdentity();
void setupPins();
void connectWiFi();
void connectMQTT();
void mqttCallback(char* topic, byte* payload, unsigned int length);

bool validDHT(float t, float h);
void readDHTAccumulate();
int  readSoilMoisturePercent();
void readSoilAccumulate();

void setFanPWM(int pwm);
void setPump(bool enabled);
void stopActuators();
void checkSafety();
void sendTelemetry(float temp, float hum, float soilMoisture);
void printStatusToSerial();

// ======================================================
// 7. SETUP DEVICE ID + TOPIC
// ======================================================
void setupDeviceIdentity() {
  deviceId = "GH-" + String(ESP.getChipId());

  // Topic riêng cho từng ESP. Python server nên subscribe theo pattern:
  // greenhouse/+/data
  // greenhouse/+/status
  topicData   = "greenhouse/" + deviceId + "/data";
  topicCmd    = "greenhouse/" + deviceId + "/cmd";
  topicStatus = "greenhouse/" + deviceId + "/status";
}

// ======================================================
// 8. SETUP CHÂN PHẦN CỨNG
// ======================================================
void setupPins() {
  pinMode(FAN_ENA, OUTPUT);
  pinMode(FAN_IN1, OUTPUT);
  pinMode(FAN_IN2, OUTPUT);

  pinMode(PUMP_ENB, OUTPUT);
  pinMode(PUMP_IN3, OUTPUT);
  pinMode(PUMP_IN4, OUTPUT);

  // ESP8266 PWM mặc định không phải 0-255, nên set lại cho dễ điều khiển.
  analogWriteRange(255);
  analogWriteFreq(1000);

  stopActuators();
}

// ======================================================
// 9. KẾT NỐI WIFI
// ------------------------------------------------------
// Hàm này có timeout, không treo vô hạn.
// ======================================================
void connectWiFi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  Serial.print("Đang kết nối WiFi");

  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 10000) {
    delay(500);
    Serial.print(".");
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print(" OK | IP: ");
    Serial.println(WiFi.localIP());
  } else {
    Serial.println(" TIMEOUT");
  }
}

// ======================================================
// 10. KẾT NỐI MQTT
// ------------------------------------------------------
// LWT: nếu ESP mất kết nối, broker sẽ giữ trạng thái offline.
// ======================================================
void connectMQTT() {
  if (WiFi.status() != WL_CONNECTED) return;

  bool ok = mqttClient.connect(
    deviceId.c_str(),
    topicStatus.c_str(),
    1,
    true,
    "offline"
  );

  if (ok) {
    mqttClient.subscribe(topicCmd.c_str());
    mqttClient.publish(topicStatus.c_str(), "online", true);

    Serial.print("MQTT connected | subscribe: ");
    Serial.println(topicCmd);
  } else {
    Serial.print("MQTT failed | rc=");
    Serial.println(mqttClient.state());
  }
}

// ======================================================
// 11. ĐIỀU KHIỂN QUẠT
// ------------------------------------------------------
// pwm = 0      -> tắt quạt
// pwm = 1..79  -> ép lên FAN_MIN_START_PWM để quạt không bị kẹt
// pwm = 80..255 -> chạy theo lệnh server
// ======================================================
void setFanPWM(int pwm) {
  pwm = constrain(pwm, 0, FAN_PWM_MAX);

  if (pwm > 0 && pwm < FAN_MIN_START_PWM) {
    pwm = FAN_MIN_START_PWM;
  }

  fanPWM = pwm;

  if (fanPWM > 0) {
    digitalWrite(FAN_IN1, HIGH);
    digitalWrite(FAN_IN2, LOW);
    analogWrite(FAN_ENA, fanPWM);
  } else {
    analogWrite(FAN_ENA, 0);
    digitalWrite(FAN_IN1, LOW);
    digitalWrite(FAN_IN2, LOW);
  }
}

// ======================================================
// 12. ĐIỀU KHIỂN BƠM
// ======================================================
void setPump(bool enabled) {
  if (enabled && !pumpRunning) {
    pumpStartedAt = millis();
  }

  pumpRunning = enabled;

  if (pumpRunning) {
    digitalWrite(PUMP_IN3, HIGH);
    digitalWrite(PUMP_IN4, LOW);
    analogWrite(PUMP_ENB, PUMP_PWM_ON);
  } else {
    analogWrite(PUMP_ENB, 0);
    digitalWrite(PUMP_IN3, LOW);
    digitalWrite(PUMP_IN4, LOW);
    pumpStartedAt = 0;
  }
}

void stopActuators() {
  setFanPWM(0);
  setPump(false);
}

// ======================================================
// 13. NHẬN LỆNH MQTT TỪ PYTHON_SERVER
// ------------------------------------------------------
// JSON command khuyến nghị:
// {
//   "schema": "greenhouse.command.v1",
//   "deviceId": "GH-123456",
//   "fanPWM": 120,
//   "pump": true
// }
//
// Nếu muốn gửi cho đúng topic riêng của ESP thì deviceId có thể bỏ qua.
// Nếu có deviceId, ESP sẽ kiểm tra đúng thiết bị mới thực thi.
// ======================================================
void mqttCallback(char* topic, byte* payload, unsigned int length) {
  (void)topic;

  if (length >= MQTT_BUFFER_SIZE) {
    Serial.println("Command rejected: payload too large");
    return;
  }

  char message[MQTT_BUFFER_SIZE];
  memcpy(message, payload, length);
  message[length] = '\0';

  StaticJsonDocument<384> doc;
  DeserializationError error = deserializeJson(doc, message);

  if (error) {
    Serial.print("Command rejected: JSON parse failed | ");
    Serial.println(error.f_str());
    return;
  }

  if (!doc["schema"].is<const char*>()) {
    Serial.println("Command rejected: missing schema");
    return;
  }

  String schema = doc["schema"].as<const char*>();
  if (schema != "greenhouse.command.v1") {
    Serial.println("Command rejected: wrong schema");
    return;
  }

  if (doc["deviceId"].is<const char*>()) {
    String targetDevice = doc["deviceId"].as<const char*>();
    if (targetDevice != deviceId) {
      Serial.println("Command ignored: wrong deviceId");
      return;
    }
  }

  bool commandApplied = false;

  if (doc["fanPWM"].is<int>()) {
    setFanPWM(doc["fanPWM"].as<int>());
    commandApplied = true;
  }

  if (doc["pump"].is<bool>()) {
    setPump(doc["pump"].as<bool>());
    commandApplied = true;
  } else if (doc["pump"].is<const char*>()) {
    String pumpState = doc["pump"].as<const char*>();
    pumpState.toUpperCase();

    if (pumpState == "ON") {
      setPump(true);
      commandApplied = true;
    } else if (pumpState == "OFF") {
      setPump(false);
      commandApplied = true;
    }
  }

  if (commandApplied) {
    lastCommandAt = millis();
    Serial.printf(
      "Command applied | fanPWM=%d | pump=%s\n",
      fanPWM,
      pumpRunning ? "ON" : "OFF"
    );
  } else {
    Serial.println("Command received but no actuator field found");
  }
}

// ======================================================
// 14. KIỂM TRA DHT HỢP LỆ
// ======================================================
bool validDHT(float t, float h) {
  if (isnan(t) || isnan(h)) return false;
  if (t < -10 || t > 60) return false;
  if (h < 0 || h > 100) return false;
  return true;
}

// ======================================================
// 15. ĐỌC DHT22 THEO TRUNG BÌNH TRƯỢT
// ======================================================
void readDHTAccumulate() {
  unsigned long now = millis();
  if (now - lastDHTRead < SENSOR_READ_INTERVAL_MS) return;
  lastDHTRead = now;

  float t = dht.readTemperature();
  float h = dht.readHumidity();

  if (!validDHT(t, h)) {
    Serial.println("DHT22: lỗi đọc, bỏ qua mẫu");
    return;
  }

  tempBuf[dhtBufIndex] = t;
  humBuf[dhtBufIndex]  = h;

  dhtBufIndex = (dhtBufIndex + 1) % MOVING_AVG_SIZE;
  if (dhtBufCount < MOVING_AVG_SIZE) dhtBufCount++;

  if (dhtBufCount == MOVING_AVG_SIZE) {
    float tempSum = 0;
    float humSum  = 0;

    for (int i = 0; i < MOVING_AVG_SIZE; i++) {
      tempSum += tempBuf[i];
      humSum  += humBuf[i];
    }

    avgTemp = tempSum / MOVING_AVG_SIZE;
    avgHum  = humSum / MOVING_AVG_SIZE;
    dhtReady = true;
  }
}

// ======================================================
// 16. ĐỌC ĐỘ ẨM ĐẤT DẠNG PHẦN TRĂM
// ======================================================
int readSoilMoisturePercent() {
  long sum = 0;

  for (int i = 0; i < SOIL_READ_SAMPLES; i++) {
    sum += analogRead(SOIL_MOISTURE_PIN);
    delay(5); // delay ngắn để ADC ổn định hơn
  }

  int raw = sum / SOIL_READ_SAMPLES;
  lastSoilRaw = raw;

  int percent = map(raw, SOIL_DRY_RAW, SOIL_WET_RAW, 0, 100);
  percent = constrain(percent, 0, 100);

  return percent;
}

// ======================================================
// 17. ĐỌC ĐỘ ẨM ĐẤT THEO TRUNG BÌNH TRƯỢT
// ======================================================
void readSoilAccumulate() {
  unsigned long now = millis();
  if (now - lastSoilRead < SENSOR_READ_INTERVAL_MS) return;
  lastSoilRead = now;

  int sample = readSoilMoisturePercent();

  soilBuf[soilBufIndex] = (float)sample;
  soilBufIndex = (soilBufIndex + 1) % MOVING_AVG_SIZE;
  if (soilBufCount < MOVING_AVG_SIZE) soilBufCount++;

  if (soilBufCount == MOVING_AVG_SIZE) {
    float soilSum = 0;

    for (int i = 0; i < MOVING_AVG_SIZE; i++) {
      soilSum += soilBuf[i];
    }

    avgSoilMoisture = soilSum / MOVING_AVG_SIZE;
    soilReady = true;
  }
}

// ======================================================
// 18. KIỂM TRA AN TOÀN
// ======================================================
void checkSafety() {
  unsigned long now = millis();

  // Nếu bơm chạy quá thời gian cho phép thì tắt.
  if (pumpRunning && pumpStartedAt > 0 && now - pumpStartedAt > PUMP_MAX_RUN_MS) {
    setPump(false);
    Serial.println("Safety: bơm bị tắt vì chạy quá thời gian cho phép");
  }

  // Nếu server lâu không gửi lệnh mới thì tắt toàn bộ actuator.
  if (lastCommandAt > 0 && now - lastCommandAt > COMMAND_TIMEOUT_MS) {
    stopActuators();
    lastCommandAt = 0;
    Serial.println("Safety: command timeout, đã tắt actuator");
  }
}

// ======================================================
// 19. GỬI TELEMETRY MQTT
// ======================================================
void sendTelemetry(float temp, float hum, float soilMoisture) {
  StaticJsonDocument<640> doc;

  doc["schema"]   = "greenhouse.telemetry.v1";
  doc["deviceId"] = deviceId;
  doc["seq"]      = telemetrySeq++;
  doc["uptimeMs"] = millis();

  JsonObject sensors = doc.createNestedObject("sensors");
  sensors["airTempC"]         = temp;
  sensors["airHumidityPct"]   = hum;
  sensors["soilMoisturePct"]  = soilMoisture;
  sensors["soilMoistureRaw"]  = lastSoilRaw;

  JsonObject actuators = doc.createNestedObject("actuators");
  actuators["fanPwm"] = fanPWM;
  actuators["fan"]    = fanPWM > 0;
  actuators["pump"]   = pumpRunning;

  JsonObject health = doc.createNestedObject("health");
  health["heap"]             = ESP.getFreeHeap();
  health["wifiRssi"]         = WiFi.RSSI();
  health["mqttConnected"]    = mqttClient.connected();
  health["lastCommandAgeMs"] = lastCommandAt > 0 ? millis() - lastCommandAt : -1;
  health["pumpRunMs"]        = pumpRunning && pumpStartedAt > 0 ? millis() - pumpStartedAt : 0;
  health["firmware"]         = "esp8266-greenhouse-v1.1.0";
  health["dhtOk"] = validDHT(temp, hum);

  char buffer[MQTT_BUFFER_SIZE];
  size_t n = serializeJson(doc, buffer, sizeof(buffer));

  if (n == 0) {
    Serial.println("Telemetry failed: JSON buffer too small");
    return;
  }

  bool ok = mqttClient.publish(topicData.c_str(), buffer, n);

  if (!ok) {
    Serial.println("Telemetry publish failed");
  }
}

// ======================================================
// 20. IN TRẠNG THÁI RA SERIAL MONITOR
// ======================================================
void printStatusToSerial() {
  Serial.printf(
    "T:%.1fC | H:%.1f%% | Soil:%.1f%% raw:%d | Pump:%s | Fan:%s PWM:%d | RAM:%u | RSSI:%d\n",
    avgTemp,
    avgHum,
    avgSoilMoisture,
    lastSoilRaw,
    pumpRunning ? "ON" : "OFF",
    fanPWM > 0 ? "ON" : "OFF",
    fanPWM,
    ESP.getFreeHeap(),
    WiFi.RSSI()
  );
}

// ======================================================
// 21. SETUP
// ======================================================
void setup() {
  Serial.begin(9600);
  delay(100);

  setupDeviceIdentity();
  setupPins();

  dht.begin();

  mqttClient.setServer(MQTT_SERVER, MQTT_PORT);
  mqttClient.setCallback(mqttCallback);
  mqttClient.setBufferSize(MQTT_BUFFER_SIZE);
  mqttClient.setKeepAlive(30);

  Serial.println();
  Serial.println("===== ESP8266 Greenhouse Node Start =====");
  Serial.print("Device ID: ");
  Serial.println(deviceId);
  Serial.print("Data topic: ");
  Serial.println(topicData);
  Serial.print("Command topic: ");
  Serial.println(topicCmd);

  connectWiFi();
  connectMQTT();
}

// ======================================================
// 22. LOOP CHÍNH
// ======================================================
void loop() {
  unsigned long now = millis();

  // 1. WiFi reconnect không blocking quá lâu.
  if (WiFi.status() != WL_CONNECTED) {
    if (now - lastWiFiTry >= WIFI_RETRY_INTERVAL_MS) {
      lastWiFiTry = now;
      WiFi.disconnect();
      connectWiFi();
    }
  }

  // 2. MQTT reconnect khi WiFi đã có.
  if (WiFi.status() == WL_CONNECTED) {
    if (!mqttClient.connected()) {
      if (now - lastMQTTTry >= MQTT_RETRY_INTERVAL_MS) {
        lastMQTTTry = now;
        connectMQTT();
      }
    } else {
      mqttClient.loop();
    }
  }

  // 3. Đọc cảm biến theo chu kỳ nội bộ.
  readDHTAccumulate();
  readSoilAccumulate();

  // 4. Luôn kiểm tra safety.
  checkSafety();

  // 5. Gửi telemetry khi đủ dữ liệu và tới chu kỳ gửi.
  if (dhtReady && soilReady && now - lastTelemetryAt >= TELEMETRY_INTERVAL_MS) {
    lastTelemetryAt = now;

    if (mqttClient.connected()) {
      sendTelemetry(avgTemp, avgHum, avgSoilMoisture);
    }

    printStatusToSerial();

    // Reset cờ để chu kỳ sau phải có dữ liệu mới rồi mới gửi.
    dhtReady = false;
    soilReady = false;
  }

  // 6. Nhường CPU cho WiFi stack của ESP8266.
  yield();
}
