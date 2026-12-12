"""Wheat crop parameters: growth stages, crop coefficients and root depth.

Default values follow FAO-56 Tables 11, 12 and 22 for spring wheat, with stage
lengths stretched to a 130-day highland cycle typical of irrigated bread wheat
in the Ethiopian central highlands. All values are configurable per crop record
(crop_information table) so that calibrated, variety-specific values can replace
these defaults.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# Agronomic growth stages (approximate Zadoks codes) and their start in days
# after sowing (DAS) for a 130-day cycle.
GROWTH_STAGES: list[tuple[str, int, int]] = [
    # (name, start DAS, zadoks code)
    ("SOWING_EMERGENCE", 0, 0),
    ("TILLERING", 15, 21),
    ("STEM_ELONGATION", 40, 31),
    ("BOOTING", 60, 41),
    ("HEADING", 70, 55),
    ("FLOWERING", 78, 65),
    ("GRAIN_FILLING", 85, 75),
    ("MATURITY", 115, 90),
    ("HARVEST_READY", 130, 99),
]


@dataclass
class WheatParameters:
    kc_ini: float = 0.40   # FAO-56 Table 12 gives 0.3; 0.4 accounts for early irrigation wetting
    kc_mid: float = 1.15
    kc_end: float = 0.30
    l_ini: int = 20        # FAO-56 stage lengths (days) - initial
    l_dev: int = 30        # crop development
    l_mid: int = 50        # mid-season
    l_late: int = 30       # late season
    zr_min_m: float = 0.30
    zr_max_m: float = 1.00
    p_base: float = 0.55   # FAO-56 Table 22 depletion fraction for wheat
    stage_table: list[tuple[str, int, int]] = field(default_factory=lambda: list(GROWTH_STAGES))

    @property
    def season_length(self) -> int:
        return self.l_ini + self.l_dev + self.l_mid + self.l_late

    def kc(self, das: float) -> float:
        """Single crop coefficient curve (FAO-56 Fig. 25, linear interpolation)."""
        a = self.l_ini
        b = a + self.l_dev
        c = b + self.l_mid
        d = c + self.l_late
        if das <= a:
            return self.kc_ini
        if das <= b:
            return self.kc_ini + (das - a) / self.l_dev * (self.kc_mid - self.kc_ini)
        if das <= c:
            return self.kc_mid
        if das <= d:
            return self.kc_mid + (das - c) / self.l_late * (self.kc_end - self.kc_mid)
        return self.kc_end

    def root_depth(self, das: float) -> float:
        """Effective root depth (m), growing linearly until the start of mid-season."""
        full = self.l_ini + self.l_dev
        if das <= 0:
            return self.zr_min_m
        if das >= full:
            return self.zr_max_m
        return self.zr_min_m + (self.zr_max_m - self.zr_min_m) * das / full

    def depletion_fraction(self, etc_mm: float) -> float:
        """FAO-56 Table 22 footnote: p adjusted for ETc, p = p_table + 0.04 (5 - ETc), 0.1 <= p <= 0.8."""
        return float(min(0.8, max(0.1, self.p_base + 0.04 * (5.0 - etc_mm))))

    def growth_stage(self, das: float) -> tuple[str, int]:
        name, code = self.stage_table[0][0], self.stage_table[0][2]
        for stage_name, start, zadoks in self.stage_table:
            if das >= start:
                name, code = stage_name, zadoks
        return name, code

    @classmethod
    def from_record(cls, rec: dict | None) -> "WheatParameters":
        if not rec:
            return cls()
        kwargs = {}
        for k in ("kc_ini", "kc_mid", "kc_end", "zr_min_m", "zr_max_m", "p_base"):
            if rec.get(k) is not None:
                kwargs[k] = float(rec[k])
        for k in ("l_ini", "l_dev", "l_mid", "l_late"):
            if rec.get(k) is not None:
                kwargs[k] = int(rec[k])
        return cls(**kwargs)
