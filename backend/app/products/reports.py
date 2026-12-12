"""PDF report builder (ReportLab)."""
from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..core.db import engine, one, rows
from .generator import SYN_NOTE, render_map_png

REPORTS = {
    "soil_monitoring": ("Soil monitoring report", "soil_moisture"),
    "irrigation": ("Irrigation recommendation report", "irrigation_requirement"),
    "wheat_growth": ("Wheat growth monitoring report", "crop_condition"),
    "yield_forecast": ("Wheat yield forecasting report", "yield_distribution"),
    "spectral_analysis": ("Spectral analysis report", "vegetation_index"),
    "productivity": ("Agricultural productivity report", "production_potential"),
    "farm_performance": ("Farm performance summary", "plot_map"),
}

METHODS = {
    "soil_monitoring": "Hourly soil-node observations validated for range, staleness, stuck values and spikes; short gaps (<=3 h) "
                       "linearly interpolated and flagged. Soil properties from laboratory/field samples (0-30 cm).",
    "irrigation": "FAO-56 root-zone water balance: TAW = 1000(thetaFC - thetaWP)Zr, RAW = p*TAW, ETc = Kc*ETo (Penman-Monteith). "
                  "States: NORMAL, MONITOR, IRRIGATION REQUIRED, RAINFALL DELAY, SENSOR WARNING, SYSTEM ERROR. Gross = net / Ea.",
    "wheat_growth": "Weekly crop observations (growth stage, LAI, canopy cover, disease score) combined with UAV red-edge indices.",
    "yield_forecast": "Five regression models (MLR, RF, XGBoost, LightGBM, SVR) trained on plot-season features; farm-grouped hold-out "
                      "and GroupKFold CV prevent leakage; ensemble of the three best models with 90 % prediction interval.",
    "spectral_analysis": "Surface reflectance (Green, Red, Red-Edge, NIR); CRS verification, NoData/outlier/cloud/shadow and bare-soil "
                         "masking; plot zonal statistics; NDVI, NDRE, GNDVI, SAVI, OSAVI, CIre, CIg, MTCI, MCARI2, EVI2; GLCM texture.",
    "productivity": "Forecast production = forecast yield x plot area, aggregated to farm and location; compared with historical harvests.",
    "farm_performance": "Per-farm aggregation of area, soil, irrigation water applied, irrigation status and forecast production.",
}


def _table(data, widths=None, header=True):
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("FONT", (0, 0), (-1, -1), "Helvetica", 7.5), ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
             ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]
    if header:
        style += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1b5e20")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                  ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 7.5)]
    t.setStyle(TableStyle(style))
    return t


def _f(v, nd=2):
    if v is None:
        return "-"
    if isinstance(v, (int, float)):
        return f"{v:.{nd}f}"
    return str(v)


def build_report(report_type: str, location_id: int | None, path: Path) -> dict:
    if report_type not in REPORTS:
        raise KeyError(f"unknown report {report_type}; choose from {sorted(REPORTS)}")
    title, map_layer = REPORTS[report_type]
    ss = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=ss["Normal"], fontSize=8, leading=10)
    warn = ParagraphStyle("warn", parent=small, textColor=colors.HexColor("#b71c1c"), fontName="Helvetica-Bold")
    loc_flt = "" if location_id is None else " AND f.location_id = :loc"
    with engine.connect() as conn:
        loc = one(conn, "SELECT name, code FROM locations WHERE location_id = :l", l=location_id) if location_id else {
            "name": "All demonstration locations", "code": "ALL"}
        syn = bool(one(conn, "SELECT bool_or(p.is_synthetic) s FROM agricultural_plots p JOIN farms f USING (farm_id) WHERE TRUE" + loc_flt,
                       loc=location_id)["s"])
        story = []
        story.append(Paragraph(title, ss["Title"]))
        meta = [["Location", loc["name"]], ["Date", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")],
                ["Data sources", "PostGIS database: plots, soil samples, IoT observations, weather (ETo), imagery-derived indices, "
                                 "irrigation recommendations, yield models"],
                ["Methodology", METHODS[report_type]],
                ["Limitations", (SYN_NOTE + " ") if syn else "" + "Plot-level aggregation hides within-plot variability; model outputs "
                 "carry uncertainty stated in the tables."]]
        story.append(_table([[Paragraph(f"<b>{a}</b>", small), Paragraph(b, small)] for a, b in meta], [3 * cm, 14 * cm], header=False))
        if syn:
            story.append(Spacer(1, 4))
            story.append(Paragraph("SYNTHETIC DEMONSTRATION DATA - NOT FIELD MEASUREMENTS", warn))
        story.append(Spacer(1, 8))
        png, _ = render_map_png(map_layer, location_id)
        story.append(Image(io.BytesIO(png), width=15 * cm, height=12.5 * cm))
        story.append(Spacer(1, 6))
        sections = []
        if report_type in ("soil_monitoring", "farm_performance", "productivity"):
            d = rows(conn, "SELECT * FROM v_soil_variability" + ("" if location_id is None else " WHERE location_code = :c"), c=loc["code"])
            story.append(Paragraph("Soil spatial variability", ss["Heading3"]))
            story.append(_table([["Location", "n", "pH mean", "pH sd", "OM %", "OM CV %", "Clay %", "FC", "WP", "EC dS/m"]] +
                                [[r["location_name"][:22], r["n_samples"], _f(r["ph_mean"]), _f(r["ph_sd"]), _f(r["om_mean"]), _f(r["om_cv_pct"], 1),
                                  _f(r["clay_mean"], 1), _f(r["fc_mean"], 3), _f(r["wp_mean"], 3), _f(r["ec_mean"], 3)] for r in d]))
            sections.append("soil_variability")
        if report_type in ("soil_monitoring", "irrigation"):
            d = rows(conn, f"""SELECT p.code, r.status, r.soil_moisture_vwc_pct, r.threshold_vwc_pct, r.depletion_mm, r.raw_mm, r.etc_mm_day,
                               r.gross_irrigation_mm, r.duration_min, r.growth_stage, r.as_of
                               FROM v_latest_recommendation r JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                               WHERE TRUE {loc_flt} ORDER BY p.code""", loc=location_id)
            story.append(Paragraph("Plot irrigation status (latest decision engine run)", ss["Heading3"]))
            story.append(_table([["Plot", "Status", "VWC %", "Threshold %", "Dr mm", "RAW mm", "ETc mm/d", "Gross mm", "Duration min", "Stage"]] +
                                [[r["code"], r["status"], _f(r["soil_moisture_vwc_pct"], 1), _f(r["threshold_vwc_pct"], 1), _f(r["depletion_mm"], 1),
                                  _f(r["raw_mm"], 1), _f(r["etc_mm_day"]), _f(r["gross_irrigation_mm"], 1), _f(r["duration_min"], 0),
                                  (r["growth_stage"] or "")[:14]] for r in d]))
            sections.append("irrigation_status")
        if report_type == "soil_monitoring":
            d = rows(conn, f"""SELECT st.station_code, st.status, o.observed_at, o.vwc_pct, o.quality_flag, o.data_source
                               FROM v_latest_soil_moisture o JOIN iot_sensor_stations st USING (station_id) JOIN farms f ON f.farm_id = st.farm_id
                               WHERE TRUE {loc_flt} ORDER BY st.station_code""", loc=location_id)
            story.append(Paragraph("Sensor status", ss["Heading3"]))
            story.append(_table([["Station", "Status", "Last observation", "VWC %", "Quality", "Source"]] +
                                [[r["station_code"], r["status"], str(r["observed_at"])[:16], _f(r["vwc_pct"], 1), r["quality_flag"], r["data_source"]]
                                 for r in d]))
        if report_type in ("wheat_growth", "spectral_analysis"):
            d = rows(conn, f"""SELECT p.code, max(v.mean) FILTER (WHERE index_name='NDVI') ndvi, max(v.mean) FILTER (WHERE index_name='NDRE') ndre,
                               max(v.mean) FILTER (WHERE index_name='GNDVI') gndvi, max(v.mean) FILTER (WHERE index_name='OSAVI') osavi,
                               max(v.mean) FILTER (WHERE index_name='CIRE') cire, max(t.contrast) contrast, max(t.homogeneity) homog,
                               max(t.entropy) entropy
                               FROM vegetation_indices v JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                               LEFT JOIN spatial_texture_features t ON t.plot_id = p.plot_id AND t.source_type='UAV' AND t.input_layer='NDVI'
                               WHERE v.source_type='UAV' {loc_flt} GROUP BY p.code ORDER BY p.code""", loc=location_id)
            story.append(Paragraph("Plot spectral statistics (UAV)", ss["Heading3"]))
            story.append(_table([["Plot", "NDVI", "NDRE", "GNDVI", "OSAVI", "CIre", "GLCM contrast", "Homogeneity", "Entropy"]] +
                                [[r["code"], _f(r["ndvi"], 3), _f(r["ndre"], 3), _f(r["gndvi"], 3), _f(r["osavi"], 3), _f(r["cire"], 2),
                                  _f(r["contrast"], 2), _f(r["homog"], 3), _f(r["entropy"], 2)] for r in d]))
            sections.append("spectral")
        if report_type == "wheat_growth":
            d = rows(conn, f"""SELECT DISTINCT ON (g.plot_id) p.code, g.observed_on, g.das, g.growth_stage, g.lai, g.canopy_cover_pct,
                               g.disease_score, g.water_stress_index FROM crop_growth_observations g JOIN agricultural_plots p USING (plot_id)
                               JOIN farms f ON f.farm_id = p.farm_id WHERE TRUE {loc_flt} ORDER BY g.plot_id, g.observed_on DESC""", loc=location_id)
            story.append(Paragraph("Latest crop growth observations", ss["Heading3"]))
            story.append(_table([["Plot", "Date", "DAS", "Stage", "LAI", "Cover %", "Disease (0-9)", "Water stress"]] +
                                [[r["code"], r["observed_on"], r["das"], r["growth_stage"], _f(r["lai"]), _f(r["canopy_cover_pct"], 0),
                                  r["disease_score"], _f(r["water_stress_index"])] for r in d]))
        if report_type in ("yield_forecast", "productivity", "farm_performance"):
            d = rows(conn, f"""SELECT f.code farm, l.name loc, count(*) n, sum(p.area_ha) area, avg(y.predicted_yield_t_ha) yld,
                               sum(y.predicted_production_t) prod, avg(y.upper_t_ha - y.lower_t_ha) piw, max(y.validation_status) vs,
                               (SELECT sum(e.applied_depth_mm * pp.area_ha * 10) FROM irrigation_events e JOIN agricultural_plots pp USING (plot_id)
                                WHERE pp.farm_id = f.farm_id) water_m3
                               FROM v_latest_yield_prediction y JOIN agricultural_plots p USING (plot_id) JOIN farms f ON f.farm_id = p.farm_id
                               JOIN locations l ON l.location_id = f.location_id WHERE TRUE {loc_flt} GROUP BY f.farm_id, f.code, l.name ORDER BY f.code""",
                     loc=location_id)
            story.append(Paragraph("Farm-level yield forecast and production", ss["Heading3"]))
            story.append(_table([["Farm", "Plots", "Area ha", "Mean yield t/ha", "Production t", "Mean 90% PI width", "Irrigation m3", "Validation"]] +
                                [[r["farm"], r["n"], _f(r["area"], 1), _f(r["yld"]), _f(r["prod"], 1), _f(r["piw"]), _f(r["water_m3"], 0), r["vs"]] for r in d]))
            sections.append("farm_production")
            hist = rows(conn, "SELECT * FROM v_wheat_production" + ("" if location_id is None else " WHERE location_code = :c") +
                        " ORDER BY location_code, season_label", c=loc["code"])
            story.append(Paragraph("Historical wheat production (harvest records)", ss["Heading3"]))
            story.append(_table([["Location", "Season", "Plots", "Mean t/ha", "SD", "Min", "Max", "Production t"]] +
                                [[r["location_code"], r["season_label"], r["n_plots"], _f(r["mean_yield_t_ha"]), _f(r["sd_yield_t_ha"]),
                                  _f(r["min_yield_t_ha"]), _f(r["max_yield_t_ha"]), _f(r["total_production_t"], 1)] for r in hist]))
        if report_type == "yield_forecast":
            m = rows(conn, "SELECT model_name, metrics, cv_metrics FROM ml_models WHERE is_active ORDER BY model_name")
            story.append(Paragraph("Model performance (farm-grouped hold-out test set)", ss["Heading3"]))
            story.append(_table([["Model", "R2", "RMSE t/ha", "MAE t/ha", "MAPE %", "CV RMSE"]] +
                                [[r["model_name"], _f(r["metrics"]["test"]["r2"], 3), _f(r["metrics"]["test"]["rmse"], 3),
                                  _f(r["metrics"]["test"]["mae"], 3), _f(r["metrics"]["test"]["mape_pct"], 1),
                                  _f((r["cv_metrics"] or {}).get("rmse"), 3)] for r in m]))
            story.append(Paragraph("Forecasts are SYNTHETIC DEMONSTRATION predictions until validated against harvested yield "
                                   "measurements (validation_status = VALIDATED_AGAINST_HARVEST).", warn if syn else small))
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=1.6 * cm, rightMargin=1.6 * cm, topMargin=1.5 * cm, bottomMargin=1.5 * cm,
                            title=title, author="Integrated Smart Precision Agriculture IS")

    def footer(canvas, doc_):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#b71c1c") if syn else colors.grey)
        canvas.drawString(1.6 * cm, 1 * cm, ("SYNTHETIC DEMONSTRATION DATA | " if syn else "") + f"{title} | {loc['name']} | page {doc_.page}")
        canvas.restoreState()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return {"title": f"{title} - {loc['name']}", "is_synthetic": syn, "sections": sections,
            "data_sources": "PostGIS: plots, soil, IoT observations, weather, imagery-derived indices, recommendations, models",
            "methodology": METHODS[report_type], "limitations": SYN_NOTE if syn else "See report"}
