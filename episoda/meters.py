"""Runtime meters and banded stance distillation."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .config import iso
from .emotion import detect_mood


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


@dataclass
class Meters:
    """Observed interaction state; None means unobserved."""

    closeness: float | None = None
    energy: float | None = None
    confusion: float | None = None
    defensiveness: float | None = None
    status: dict[str, str] = field(default_factory=dict)
    source: str = "unobserved"
    updated_at: str | None = None

    @classmethod
    def baseline(cls) -> "Meters":
        return cls(
            closeness=0.75,
            energy=0.55,
            confusion=0.15,
            defensiveness=0.10,
            status={
                "closeness": "baseline",
                "energy": "baseline",
                "confusion": "baseline",
                "defensiveness": "baseline",
            },
            source="canonical-baseline",
            updated_at=iso(),
        )

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "Meters":
        if not data:
            return cls.baseline()
        return cls(
            closeness=data.get("closeness"),
            energy=data.get("energy"),
            confusion=data.get("confusion"),
            defensiveness=data.get("defensiveness"),
            status=dict(data.get("status") or {}),
            source=str(data.get("source") or "stored"),
            updated_at=data.get("updated_at"),
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "closeness": self.closeness,
            "energy": self.energy,
            "confusion": self.confusion,
            "defensiveness": self.defensiveness,
            "status": self.status,
            "source": self.source,
            "updated_at": self.updated_at,
        }

    def observe(
        self,
        *,
        energy: float | None = None,
        confusion: float | None = None,
        defensiveness: float | None = None,
        closeness: float | None = None,
        source: str = "signal",
    ) -> None:
        pairs = (
            ("energy", energy),
            ("confusion", confusion),
            ("defensiveness", defensiveness),
            ("closeness", closeness),
        )
        for name, value in pairs:
            if value is None:
                continue
            old = getattr(self, name)
            new = _clamp(value) if old is None else _clamp(old * 0.7 + value * 0.3)
            setattr(self, name, round(new, 4))
            self.status[name] = "observed"
        self.source = source if self.status else self.source
        self.updated_at = iso()


@dataclass(frozen=True)
class Bands:
    closeness_band: str
    safety_band: str
    energy_band: str
    confusion_band: str
    one_line_reason: str
    mood: str = "平靜"

    def as_dict(self) -> dict[str, str]:
        return {
            "closeness_band": self.closeness_band,
            "safety_band": self.safety_band,
            "energy_band": self.energy_band,
            "confusion_band": self.confusion_band,
            "one_line_reason": self.one_line_reason,
            "mood": self.mood,
        }


def closeness_band(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value < 0.25:
        return "cold"
    if value < 0.65:
        return "neutral"
    return "warm"


def energy_band(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value < 0.35:
        return "low"
    if value < 0.70:
        return "normal"
    return "high"


def confusion_band(value: float | None) -> str:
    if value is None:
        return "unknown"
    if value < 0.30:
        return "clear"
    if value < 0.65:
        return "unsure"
    return "lost"


def safety_band(defensiveness: float | None, *, rail_hit: bool = False) -> str:
    if defensiveness is None:
        return "unknown"
    if defensiveness < 0.30:
        band = "high"
    elif defensiveness < 0.60:
        band = "mid"
    else:
        band = "low"
    if rail_hit:
        band = {"high": "mid", "mid": "low", "low": "low"}[band]
    return band


def distill(
    meters: Meters,
    *,
    is_group: bool,
    addressed: bool,
    rail_hit: bool = False,
    text: str = "",
) -> Bands:
    closeness = closeness_band(meters.closeness)
    safety = safety_band(meters.defensiveness, rail_hit=rail_hit)
    energy = energy_band(meters.energy)
    confusion = confusion_band(meters.confusion)
    parts = ["群組" if is_group else "DM"]
    if addressed:
        parts.append("被點名")
    tone = {
        ("warm", "high", "normal", "clear"): "關係暖、狀態穩、思路清楚",
    }.get((closeness, safety, energy, confusion))
    if tone is None:
        tone = f"關係{closeness}、安全感{safety}、能量{energy}、清晰度{confusion}"
    mood = detect_mood(
        text,
        energy=meters.energy,
        safety=1.0 - meters.defensiveness if meters.defensiveness is not None else None,
        confusion=meters.confusion,
    )
    return Bands(
        closeness,
        safety,
        energy,
        confusion,
        "；".join(parts) + "。心情：" + mood + "。" + tone + "。",
        mood,
    )
