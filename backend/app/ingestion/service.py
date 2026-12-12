"""Telemetry ingestion: validation -> PostGIS -> WebSocket fan-out.

Sources
  * MQTT (Mosquitto): topic agri/<location>/<station_code>/telemetry, JSON payload
  * HTTP POST /api/sensors/ingest (gateways, testing)
  * the in-process simulator (data_source = SIMULATED)

Payload example (ESP32 firmware in iot/esp32_sensor_node):
  {"station_code": "BSH-F1-P1-SN", "timestamp": "2026-12-12T08:00:00Z", "soil_moisture": 34.2,
   "soil_temp": 18.1, "relative_humidity": 48.0, "temperature": 21.3, "rainfall": 0.0,
   "status": "OK", "data_source": "IOT_LIVE"}
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone

from sqlalchemy import text

from ..core.config import settings
from ..core.db import engine
from ..core.events import hub
from .validation import validate_payload

log = logging.getLogger(__name__)
_station_cache: dict[str, dict] = {}


def _station(conn, code: str) -> dict | None:
    if code in _station_cache:
        return _station_cache[code]
    r = conn.execute(text("""SELECT station_id, plot_id, location_id, station_type, ST_Y(geom) lat, ST_X(geom) lon
                             FROM iot_sensor_stations WHERE station_code = :c"""), {"c": code}).mappings().first()
    if r:
        _station_cache[code] = dict(r)
    return _station_cache.get(code)


def ingest_payload(payload: dict, conn=None) -> dict:
    v = validate_payload(payload)
    own = conn is None
    if own:
        ctx = engine.begin()
        conn = ctx.__enter__()
    try:
        if not v.accepted:
            return {"accepted": False, "errors": v.errors}
        st = _station(conn, v.station_code)
        if st is None:
            return {"accepted": False, "errors": [f"unknown station {v.station_code}"]}
        syn = v.data_source in ("SIMULATED", "SYNTHETIC")
        vals, flags = v.values, v.flags
        p = {"s": st["station_id"], "t": v.observed_at, "ds": v.data_source, "syn": syn}
        if st["station_type"] == "SOIL_NODE":
            conn.execute(text("""INSERT INTO soil_moisture_observations (station_id, plot_id, observed_at, depth_cm, vwc_pct, soil_temp_c,
                                 sensor_status, quality_flag, data_source, is_synthetic)
                                 VALUES (:s, :plot, :t, 30, :v, :st, :ss, :q, :ds, :syn)
                                 ON CONFLICT (station_id, observed_at, depth_cm) DO NOTHING"""),
                         {**p, "plot": st["plot_id"], "v": vals["vwc_pct"] if vals["vwc_pct"] is not None and 0 <= vals["vwc_pct"] <= 100 else None,
                          "st": vals["soil_temp_c"], "ss": vals["sensor_status"], "q": flags["vwc_pct"]})
        if vals["relative_humidity_pct"] is not None:
            conn.execute(text("""INSERT INTO humidity_observations (station_id, observed_at, relative_humidity_pct, quality_flag, data_source, is_synthetic)
                                 VALUES (:s, :t, :v, :q, :ds, :syn) ON CONFLICT DO NOTHING"""),
                         {**p, "v": vals["relative_humidity_pct"] if flags["relative_humidity_pct"] == "VALID" else None,
                          "q": flags["relative_humidity_pct"]})
        if vals["air_temp_c"] is not None:
            conn.execute(text("""INSERT INTO temperature_observations (station_id, observed_at, air_temp_c, quality_flag, data_source, is_synthetic)
                                 VALUES (:s, :t, :v, :q, :ds, :syn) ON CONFLICT DO NOTHING"""),
                         {**p, "v": vals["air_temp_c"] if flags["air_temp_c"] == "VALID" else None, "q": flags["air_temp_c"]})
        conn.execute(text("""INSERT INTO weather_observations (station_id, location_id, observed_at, period, rainfall_mm, air_temp_c,
                             relative_humidity_pct, quality_flag, data_source, is_synthetic)
                             VALUES (:s, :l, :t, 'HOURLY', :r, :a, :h, :q, :ds, :syn) ON CONFLICT DO NOTHING"""),
                     {**p, "l": st["location_id"], "r": vals["rainfall_mm"] if flags["rainfall_mm"] == "VALID" else None,
                      "a": vals["air_temp_c"] if flags["air_temp_c"] == "VALID" else None,
                      "h": vals["relative_humidity_pct"] if flags["relative_humidity_pct"] == "VALID" else None,
                      "q": "VALID" if flags["rainfall_mm"] in ("VALID", "MISSING") else flags["rainfall_mm"]})
        status = "ACTIVE" if all(f in ("VALID", "MISSING") for f in flags.values()) and vals["sensor_status"] in ("OK", "ACTIVE") else "WARNING"
        conn.execute(text("""UPDATE iot_sensor_stations SET last_seen = GREATEST(coalesce(last_seen, :t), :t), status = :st
                             WHERE station_id = :s"""), {"t": v.observed_at, "st": status, "s": st["station_id"]})
    finally:
        if own:
            ctx.__exit__(None, None, None)
    event = {"station_code": v.station_code, "plot_id": st["plot_id"], "observed_at": v.observed_at.isoformat(),
             **{k: vals[k] for k in ("vwc_pct", "soil_temp_c", "relative_humidity_pct", "air_temp_c", "rainfall_mm")},
             "flags": flags, "data_source": v.data_source, "is_synthetic": syn}
    hub.publish("sensors", "reading", event)
    return {"accepted": True, "flags": flags, "station_code": v.station_code, "observed_at": v.observed_at.isoformat(),
            "data_source": v.data_source}


class MqttIngestor:
    """Subscribes to Mosquitto and ingests telemetry in a background thread."""

    def __init__(self) -> None:
        self.client = None
        self.connected = False
        self.received = 0
        self.rejected = 0

    def start(self) -> None:
        if not settings.mqtt_host:
            log.info("MQTT disabled (MQTT_HOST not set)")
            return
        import paho.mqtt.client as mqtt

        def on_connect(client, userdata, flags, reason_code, properties=None):
            self.connected = True
            client.subscribe(settings.mqtt_topic, qos=1)
            log.info("MQTT connected, subscribed to %s", settings.mqtt_topic)

        def on_disconnect(client, userdata, *args):
            self.connected = False

        def on_message(client, userdata, msg):
            try:
                payload = json.loads(msg.payload.decode("utf-8"))
                parts = msg.topic.split("/")
                if len(parts) >= 3 and not payload.get("station_code"):
                    payload["station_code"] = parts[2]
                res = ingest_payload(payload)
                self.received += 1
                if not res["accepted"]:
                    self.rejected += 1
                    log.warning("rejected telemetry on %s: %s", msg.topic, res["errors"])
            except Exception:  # noqa: BLE001
                self.rejected += 1
                log.exception("failed to ingest MQTT message on %s", msg.topic)

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="agri-backend-ingestor")
        self.client.on_connect = on_connect
        self.client.on_disconnect = on_disconnect
        self.client.on_message = on_message
        self.client.reconnect_delay_set(1, 30)
        try:
            self.client.connect_async(settings.mqtt_host, settings.mqtt_port, keepalive=30)
            self.client.loop_start()
        except Exception:  # noqa: BLE001
            log.exception("MQTT connection failed")

    def stop(self) -> None:
        if self.client is not None:
            self.client.loop_stop()
            self.client.disconnect()

    def status(self) -> dict:
        return {"enabled": bool(settings.mqtt_host), "connected": self.connected, "host": settings.mqtt_host or None,
                "topic": settings.mqtt_topic, "received": self.received, "rejected": self.rejected}


mqtt_ingestor = MqttIngestor()
