/*
 * 自架 VM 智慧生活與模擬家居 × AI & LINE 推播系統
 * Wokwi ESP32 線上模擬端程式 (HTTP 輪詢模式)
 *
 * 零件配置（最容易辨認之設計）：
 *   - GPIO 2  : 黃色 LED -> 客廳電燈 (light)
 *   - GPIO 4  : 藍色 LED -> 冷氣 (ac)
 *   - GPIO 16 : 綠色 LED -> 空氣清淨機 (purifier)
 *   - GPIO 17 : 橘色 LED -> 除濕機 (dehumidifier)
 *   - GPIO 18 : 伺服馬達 Servo -> 冷氣出風葉片（冷氣開啟時自動擺動）
 *   - GPIO 21/22 : I2C OLED (SSD1306 128x64) -> 即時顯示溫度、降雨、PM2.5 與家電狀態
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <ESP32Servo.h>

// ========== 使用前請將下方網址替換為你的 cloudflared HTTPS 公開網址 ==========
const char* SERVER_URL = "https://REPLACE_WITH_YOUR_CLOUDFLARED_URL.trycloudflare.com/api/home/status";
// 範例：const char* SERVER_URL = "https://happy-cloud-1234.trycloudflare.com/api/home/status";

const char* WIFI_SSID = "Wokwi-GUEST";
const char* WIFI_PASS = "";

// 腳位定義
const int PIN_LIGHT = 2;
const int PIN_AC = 4;
const int PIN_PURIFIER = 16;
const int PIN_DEHUM = 17;
const int PIN_SERVO = 18;

#define SCREEN_WIDTH 128
#define SCREEN_HEIGHT 64
Adafruit_SSD1306 display(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, -1);
Servo acServo;

// 狀態變數
bool stLight = false;
bool stAc = false;
bool stPurifier = false;
bool stDehum = false;
int tempMin = 24;
int tempMax = 29;
int popPct = 20;
int pm25Val = 18;
int aqiVal = 52;
String statusLine = "WAIT SERVER";

unsigned long lastPollMs = 0;
unsigned long lastServoMs = 0;
int servoAngle = 30;
int servoDir = 10;

bool isPlaceholderUrl() {
  return String(SERVER_URL).indexOf("REPLACE_WITH_YOUR") >= 0;
}

void applyHardwareState() {
  digitalWrite(PIN_LIGHT, stLight ? HIGH : LOW);
  digitalWrite(PIN_AC, stAc ? HIGH : LOW);
  digitalWrite(PIN_PURIFIER, stPurifier ? HIGH : LOW);
  digitalWrite(PIN_DEHUM, stDehum ? HIGH : LOW);
}

void renderOled() {
  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);

  display.setCursor(0, 0);
  display.println("SMART HOME [KAOHSIUNG]");
  display.drawLine(0, 10, 127, 10, SSD1306_WHITE);

  display.setCursor(0, 14);
  display.printf("Temp: %d-%dC  Rain:%d%%", tempMin, tempMax, popPct);

  display.setCursor(0, 26);
  display.printf("PM2.5:%d  AQI:%d", pm25Val, aqiVal);

  display.setCursor(0, 39);
  display.printf("L:%s  AC:%s", stLight ? "ON " : "OFF", stAc ? "ON " : "OFF");

  display.setCursor(0, 50);
  display.printf("P:%s  DH:%s", stPurifier ? "ON " : "OFF", stDehum ? "ON " : "OFF");

  display.display();
}

void pollServer() {
  if (isPlaceholderUrl()) {
    // 若尚未填入正式網址，自動跑內建展示動畫方便確認接線正常
    static int demoStep = 0;
    demoStep = (demoStep + 1) % 4;
    stLight = (demoStep >= 1);
    stAc = (demoStep >= 2);
    stPurifier = (demoStep >= 3);
    stDehum = (demoStep == 3);
    applyHardwareState();
    renderOled();
    Serial.println("[DEMO模式] 尚未設定 SERVER_URL，執行硬體自檢展示中...");
    return;
  }

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("WiFi 斷線，重新連線...");
    WiFi.reconnect();
    return;
  }

  WiFiClientSecure client;
  client.setInsecure();  // 略過 HTTPS 憑證鏈驗證以相容 cloudflared 臨時網址

  HTTPClient http;
  http.setTimeout(5000);
  if (!http.begin(client, SERVER_URL)) {
    Serial.println("HTTP begin 失敗");
    return;
  }

  http.addHeader("ngrok-skip-browser-warning", "true");
  int httpCode = http.GET();
  if (httpCode == HTTP_CODE_OK) {
    String payload = http.getString();
    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, payload);
    if (!err) {
      stLight = doc["light"] | false;
      stAc = doc["ac"] | false;
      stPurifier = doc["purifier"] | false;
      stDehum = doc["dehumidifier"] | false;
      tempMin = (int)(doc["temp_min"] | 24);
      tempMax = (int)(doc["temp_max"] | 29);
      popPct = (int)(doc["pop"] | 0);
      pm25Val = (int)(doc["pm25"] | 0);
      aqiVal = (int)(doc["aqi"] | 0);
      statusLine = "SYNC OK";

      applyHardwareState();
      renderOled();
      Serial.printf("[SYNC OK] L=%d AC=%d PUR=%d DEH=%d | %d-%dC POP=%d%% PM2.5=%d\n",
                    stLight, stAc, stPurifier, stDehum, tempMin, tempMax, popPct, pm25Val);
    } else {
      Serial.print("JSON 解析失敗：");
      Serial.println(err.c_str());
    }
  } else {
    Serial.printf("HTTP 請求失敗，代碼：%d\n", httpCode);
  }
  http.end();
}

void setup() {
  Serial.begin(115200);

  pinMode(PIN_LIGHT, OUTPUT);
  pinMode(PIN_AC, OUTPUT);
  pinMode(PIN_PURIFIER, OUTPUT);
  pinMode(PIN_DEHUM, OUTPUT);
  applyHardwareState();

  acServo.attach(PIN_SERVO);
  acServo.write(90);

  Wire.begin(21, 22);
  if (!display.begin(SSD1306_SWITCHCAPVCC, 0x3C)) {
    Serial.println("SSD1306 OLED 初始化失敗");
  } else {
    display.clearDisplay();
    display.setTextSize(1);
    display.setTextColor(SSD1306_WHITE);
    display.setCursor(0, 20);
    display.println("Connecting WiFi...");
    display.display();
  }

  Serial.print("連線至 Wokwi-GUEST");
  WiFi.begin(WIFI_SSID, WIFI_PASS, 6);
  while (WiFi.status() != WL_CONNECTED) {
    delay(250);
    Serial.print(".");
  }
  Serial.println("\nWiFi 已連線！");
  renderOled();
}

void loop() {
  unsigned long now = millis();

  // 每 2 秒向 VM / 本機公開網址同步一次狀態
  if (now - lastPollMs >= 2000) {
    lastPollMs = now;
    pollServer();
  }

  // 冷氣開啟時，讓伺服馬達平滑擺動（模擬出風葉片）
  if (stAc && (now - lastServoMs >= 180)) {
    lastServoMs = now;
    servoAngle += servoDir;
    if (servoAngle >= 140 || servoAngle <= 40) {
      servoDir = -servoDir;
    }
    acServo.write(servoAngle);
  } else if (!stAc && servoAngle != 90) {
    servoAngle = 90;
    acServo.write(90);
  }
}
