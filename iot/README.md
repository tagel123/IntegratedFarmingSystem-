# IoT field layer

`esp32_sensor_node/` is a **reference** sketch for a low-cost soil-moisture node
(capacitive probe + DHT22) that publishes to the platform's MQTT broker. It has
not been tested on hardware in this project; all data in the demo comes from the
software simulator (`python -m app.ingestion.simulator`), which publishes the same
JSON payloads with `"data_source": "SIMULATED"`.

The node only measures. Irrigation commands in this system are simulated, and the
backend refuses physical actuation unless an administrator enables it and a
hardware driver is installed (none ships with this repository).

Quick test without hardware (broker from docker compose):

```bash
mosquitto_pub -h localhost -t agri/BSH/BSH-F1-P1-SN/telemetry -m \
 '{"station_code":"BSH-F1-P1-SN","timestamp":"2026-12-10T08:00:00Z","soil_moisture":31.4,"temperature":18.2,"relative_humidity":61,"data_source":"SIMULATED"}'
```
