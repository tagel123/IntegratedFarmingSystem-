/*
 * Example ESP32 field sensor node (REFERENCE ONLY - not tested on hardware).
 *
 * Reads a capacitive soil-moisture probe and a DHT22 air temperature/humidity
 * sensor, and publishes JSON telemetry to the MQTT broker in the format the
 * platform's ingestion service validates:
 *
 *   topic:   agri/<LOCATION_CODE>/<STATION_CODE>/telemetry
 *   payload: {"station_code":"BSH-F1-P1-SN","timestamp":"2026-12-10T08:00:00Z",
 *             "soil_moisture":31.4,"soil_temp":null,"temperature":18.2,
 *             "relative_humidity":61,"rainfall":0,"status":"OK","data_source":"IOT_LIVE"}
 *
 * This node only MEASURES. It does not drive any pump or valve. The platform
 * ships with physical actuation disabled (HARDWARE_ACTUATION_ENABLED=false).
 *
 * Calibration: the raw ADC -> VWC conversion below is a placeholder two-point
 * linear calibration. Calibrate each probe against gravimetric samples of the
 * local soil (Vertisols at Bishoftu behave very differently from Nitisols).
 *
 * Libraries: PubSubClient (Nick O'Leary), DHT sensor library (Adafruit).
 */
#include <WiFi.h>
#include <PubSubClient.h>
#include <DHT.h>
#include <time.h>

// ---- configure per node ----------------------------------------------------
const char* WIFI_SSID     = "YOUR_WIFI";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* MQTT_HOST     = "192.168.1.10";   // machine running docker compose
const int   MQTT_PORT     = 1883;
const char* MQTT_USER     = "";               // set when the broker has a password file
const char* MQTT_PASS     = "";
const char* LOCATION_CODE = "BSH";
const char* STATION_CODE  = "BSH-F1-P1-SN";
const uint32_t INTERVAL_S = 900;              // 15 min, matches the server sampling grid

const int SOIL_PIN = 34;                      // ADC1 pin (ADC2 is unavailable with WiFi)
const int DHT_PIN  = 4;
const int RAW_DRY  = 3200;                    // ADC in air-dry soil   (calibrate!)
const int RAW_WET  = 1400;                    // ADC in saturated soil (calibrate!)
const float VWC_DRY = 5.0, VWC_WET = 50.0;    // % at those two points
// ---------------------------------------------------------------------------

DHT dht(DHT_PIN, DHT22);
WiFiClient net;
PubSubClient mqtt(net);
char topic[96];

float readSoilVwc() {
  long sum = 0;
  for (int i = 0; i < 16; i++) { sum += analogRead(SOIL_PIN); delay(5); }
  float raw = sum / 16.0;
  float vwc = VWC_DRY + (RAW_DRY - raw) * (VWC_WET - VWC_DRY) / float(RAW_DRY - RAW_WET);
  return vwc;   // out-of-range values are flagged server-side, not clipped here
}

void ensureConnected() {
  while (WiFi.status() != WL_CONNECTED) { WiFi.begin(WIFI_SSID, WIFI_PASSWORD); delay(5000); }
  while (!mqtt.connected()) {
    if (!mqtt.connect(STATION_CODE, MQTT_USER, MQTT_PASS)) delay(5000);
  }
}

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  dht.begin();
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  configTime(0, 0, "pool.ntp.org");           // timestamps are sent in UTC
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  snprintf(topic, sizeof(topic), "agri/%s/%s/telemetry", LOCATION_CODE, STATION_CODE);
}

void loop() {
  ensureConnected();
  mqtt.loop();
  time_t now = time(nullptr);
  struct tm t; gmtime_r(&now, &t);
  char ts[25]; strftime(ts, sizeof(ts), "%Y-%m-%dT%H:%M:%SZ", &t);

  float vwc = readSoilVwc();
  float temp = dht.readTemperature();
  float rh = dht.readHumidity();
  const char* status = (isnan(temp) || isnan(rh)) ? "DHT_ERROR" : "OK";

  char payload[320];
  snprintf(payload, sizeof(payload),
    "{\"station_code\":\"%s\",\"timestamp\":\"%s\",\"soil_moisture\":%.2f,\"soil_temp\":null,"
    "\"temperature\":%s,\"relative_humidity\":%s,\"rainfall\":0,\"status\":\"%s\",\"data_source\":\"IOT_LIVE\"}",
    STATION_CODE, ts, vwc,
    isnan(temp) ? "null" : String(temp, 1).c_str(),
    isnan(rh) ? "null" : String(rh, 0).c_str(), status);
  mqtt.publish(topic, payload, false);
  Serial.println(payload);

  // deep sleep would save power on battery nodes; kept simple here
  for (uint32_t s = 0; s < INTERVAL_S; s++) { mqtt.loop(); delay(1000); }
}
