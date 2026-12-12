"""Live SIMULATED sensor stream for demonstrations.

Continues each soil node from its last stored observation using a simple hourly
root-zone water balance (ETc depletion, simulated irrigation events, rainfall),
and publishes readings labelled data_source = "SIMULATED" either to MQTT (as a
real ESP32 node would) or directly to the ingestion service. Readings from this
module are never presented as live field measurements.

Run standalone:  python -m app.ingestion.simulator --mqtt-host localhost --interval 60
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import random
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from ..core.db import engine, rows
from ..engines.crop import WheatParameters
from ..engines.et0 import saturation_vapour_pressure

log = logging.getLogger(__name__)
MAX_CATCHUP = timedelta(days=7)


@dataclass
class NodeState:
    code: str
    station_id: int
    plot_id: int | None
    location_id: int
    vwc: float
    fc: float
    wp: float
    sow: datetime | None
    last_ts: datetime
    fault: str | None
    tmin: float = 8.0
    tmax: float = 25.0
    rh_mean: float = 55.0
    et0: float = 4.5


class Simulator:
    def __init__(self, publish) -> None:
        self.publish = publish
        self.nodes: dict[str, NodeState] = {}
        self.last_irrigation_check = datetime.now(timezone.utc)
        self.rng = random.Random(7)

    def load(self) -> None:
        with engine.connect() as conn:
            data = rows(conn, """
                SELECT s.station_code, s.station_id, s.plot_id, s.location_id, s.status,
                       o.vwc_pct, o.observed_at, o.quality_flag,
                       soil.fc, soil.wp, c.sowing_date,
                       w.tmin_c, w.tmax_c, w.relative_humidity_pct, w.et0_mm
                FROM iot_sensor_stations s
                LEFT JOIN LATERAL (SELECT vwc_pct, observed_at, quality_flag FROM soil_moisture_observations
                                   WHERE station_id = s.station_id AND vwc_pct IS NOT NULL ORDER BY observed_at DESC LIMIT 1) o ON TRUE
                LEFT JOIN LATERAL (SELECT avg(field_capacity_vwc) fc, avg(wilting_point_vwc) wp FROM soil_properties
                                   WHERE plot_id = s.plot_id AND depth_top_cm < 30) soil ON TRUE
                LEFT JOIN v_current_crop c ON c.plot_id = s.plot_id
                LEFT JOIN LATERAL (SELECT tmin_c, tmax_c, relative_humidity_pct, et0_mm FROM weather_observations
                                   WHERE location_id = s.location_id AND period = 'DAILY' ORDER BY observed_at DESC LIMIT 1) w ON TRUE
                WHERE s.station_type = 'SOIL_NODE' AND s.status <> 'DECOMMISSIONED'""")
        now = datetime.now(timezone.utc)
        for r in data:
            last = datetime.fromisoformat(r["observed_at"]) if r["observed_at"] else now - timedelta(hours=1)
            fault = None
            if r["status"] == "OFFLINE":
                fault = "OFFLINE"
            elif r["quality_flag"] == "STUCK":
                fault = "STUCK"
            elif r["status"] == "WARNING":
                fault = "OUT_OF_RANGE"
            self.nodes[r["station_code"]] = NodeState(
                code=r["station_code"], station_id=r["station_id"], plot_id=r["plot_id"], location_id=r["location_id"],
                vwc=float(r["vwc_pct"] or 35.0), fc=float(r["fc"] or 0.4) * 100, wp=float(r["wp"] or 0.25) * 100,
                sow=datetime.fromisoformat(str(r["sowing_date"])).replace(tzinfo=timezone.utc) if r["sowing_date"] else None,
                last_ts=max(last, now - MAX_CATCHUP), fault=fault, tmin=float(r["tmin_c"] or 8), tmax=float(r["tmax_c"] or 25),
                rh_mean=float(r["relative_humidity_pct"] or 55), et0=float(r["et0_mm"] or 4.5))
        log.info("simulator loaded %d soil nodes", len(self.nodes))

    def _irrigation_since(self, since: datetime) -> dict[int, float]:
        with engine.connect() as conn:
            data = rows(conn, """SELECT plot_id, sum(applied_depth_mm * coalesce((SELECT application_efficiency FROM irrigation_infrastructure v
                                   WHERE v.infra_id = e.valve_infra_id), 0.75)) AS net
                                 FROM irrigation_events e WHERE status IN ('COMPLETED','ABORTED','EMERGENCY_STOP')
                                 AND ended_at > :t AND actuation = 'SIMULATED' GROUP BY plot_id""", t=since)
        return {r["plot_id"]: float(r["net"] or 0) for r in data}

    def _air(self, n: NodeState, ts: datetime) -> tuple[float, float]:
        h_local = (ts.hour + 3) % 24
        frac = (math.sin(math.pi * (h_local - 8) / 12.0) + 1) / 2 if 2 <= h_local <= 20 else 0.05
        t = n.tmin + (n.tmax - n.tmin) * frac + self.rng.gauss(0, 0.3)
        ea = n.rh_mean / 100 * (saturation_vapour_pressure(n.tmin) + saturation_vapour_pressure(n.tmax)) / 2
        rh = max(8.0, min(99.0, 100 * ea / saturation_vapour_pressure(t) + self.rng.gauss(0, 1.5)))
        return t, rh

    def step_node(self, n: NodeState, ts: datetime, hours: float, irr_net_mm: float) -> dict | None:
        crop = WheatParameters()
        das = (ts - n.sow).total_seconds() / 86400 if n.sow else 60
        zr = crop.root_depth(das)
        h_local = (ts.hour + 3) % 24
        w = max(0.0, math.sin(math.pi * (h_local - 6) / 13.0)) if 6 <= h_local <= 19 else 0.0
        etc_mm = crop.kc(das) * n.et0 * w / 8.3 * hours  # sum of hourly weights ~ 8.3
        taw = (n.fc - n.wp) * 10 * zr
        dr = (n.fc - n.vwc) * 10 * zr
        p = crop.depletion_fraction(crop.kc(das) * n.et0)
        ks = 1.0 if dr <= p * taw else max(0.0, (taw - dr) / ((1 - p) * taw))
        dr = max(0.0, min(taw, dr + ks * etc_mm - irr_net_mm))
        n.vwc = n.fc - dr / (10 * zr)
        n.last_ts = ts
        if n.fault == "OFFLINE":
            return None
        t, rh = self._air(n, ts)
        vwc = round(n.vwc + self.rng.gauss(0, 0.3), 2)
        status = "OK"
        if n.fault == "STUCK":
            vwc = getattr(n, "_stuck", None) or vwc
            n._stuck = vwc  # type: ignore[attr-defined]
        elif n.fault == "OUT_OF_RANGE":
            vwc, status = round(self.rng.uniform(0.2, 0.6), 2), "ERR_PROBE"
        return {"station_code": n.code, "timestamp": ts.strftime("%Y-%m-%dT%H:%M:%SZ"), "soil_moisture": vwc,
                "soil_temp": round(0.6 * t + 0.4 * (n.tmin + n.tmax) / 2 + 1.5, 2), "relative_humidity": round(rh, 1),
                "temperature": round(t, 2), "rainfall": 0.0, "status": status, "data_source": "SIMULATED"}

    def tick(self, now: datetime | None = None) -> int:
        now = now or datetime.now(timezone.utc)
        irr = self._irrigation_since(self.last_irrigation_check)
        self.last_irrigation_check = now
        sent = 0
        for n in self.nodes.values():
            applied = False
            # hourly catch-up from the last observation, then one reading at 'now'
            while now - n.last_ts > timedelta(hours=1):
                ts = n.last_ts + timedelta(hours=1)
                payload = self.step_node(n, ts, 1.0, 0.0 if applied else irr.get(n.plot_id, 0.0))
                applied = True
                if payload:
                    self.publish(payload)
                    sent += 1
            hours = (now - n.last_ts).total_seconds() / 3600
            if hours > 0:
                payload = self.step_node(n, now, hours, 0.0 if applied else irr.get(n.plot_id, 0.0))
                if payload:
                    self.publish(payload)
                    sent += 1
        return sent


def run_inprocess(stop_event, interval: float) -> None:
    from .service import ingest_payload
    sim = Simulator(lambda p: ingest_payload(p))
    sim.load()
    while not stop_event.is_set():
        try:
            n = sim.tick()
            log.info("simulator published %d SIMULATED readings", n)
        except Exception:  # noqa: BLE001
            log.exception("simulator tick failed")
        stop_event.wait(interval)


def main() -> None:
    ap = argparse.ArgumentParser(description="SIMULATED sensor publisher")
    ap.add_argument("--mqtt-host", default="localhost")
    ap.add_argument("--mqtt-port", type=int, default=1883)
    ap.add_argument("--interval", type=float, default=60.0)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    import paho.mqtt.client as mqtt
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="agri-simulator")
    for attempt in range(30):
        try:
            client.connect(args.mqtt_host, args.mqtt_port, keepalive=30)
            break
        except OSError:
            log.warning("waiting for MQTT broker %s:%s", args.mqtt_host, args.mqtt_port)
            time.sleep(2)
    client.loop_start()
    with engine.connect() as conn:
        codes = {r["station_code"]: r["code"] for r in rows(conn, """SELECT s.station_code, l.code FROM iot_sensor_stations s
                                                                     JOIN locations l USING (location_id)""")}

    def publish(p):
        client.publish(f"agri/{codes.get(p['station_code'], 'X')}/{p['station_code']}/telemetry", json.dumps(p), qos=1)

    sim = Simulator(publish)
    sim.load()
    while True:
        n = sim.tick()
        log.info("published %d SIMULATED readings to MQTT", n)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
