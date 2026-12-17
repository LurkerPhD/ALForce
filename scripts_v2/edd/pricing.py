"""Table-driven token-based API cost calculator for ALForce harness views.

Pure standard-library pricing loader & calculator (zero DB, Temporal, or UI
dependencies).  Model schedules live in :data:`DEFAULT_PRICING_TABLE_PATH`
(``configs/model_pricing.json``) and reload automatically when edited.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_PRICING_TABLE_PATH = Path(__file__).resolve().parents[2] / 'configs' / 'model_pricing.json'
DEFAULT_PRICING_MODEL = 'deepseek-flash'

_BJ_TZ = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class ModelRates:
    """Per-1M-token rates for one pricing tier."""

    cache_hit: float
    cache_miss: float
    output: float
    cache_write: float | None = None


@dataclass(frozen=True)
class PeakSchedule:
    """Declarative weekly peak hour schedule in a model's billing timezone."""

    weekdays: tuple[int, ...]
    windows: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class ModelPricing:
    """Complete CNY/USD pricing schedule for one model loaded from JSON."""

    model_id: str
    display_name: str
    cny_rates: dict[str, ModelRates]
    usd_rates: dict[str, ModelRates]
    timezone_offset_hours: int = 8
    peak_schedule: PeakSchedule | None = None
    aliases: tuple[str, ...] = ()

    def resolve_tier(self, ts: datetime | str | None) -> str:
        """Return 'peak'/'off_peak' for scheduled models or 'standard' for flat ones."""
        if self.peak_schedule is None:
            return 'standard'
        dt = _parse_ts_in_offset(ts, self.timezone_offset_hours)
        if dt is None:
            return 'off_peak'
        if dt.weekday() in self.peak_schedule.weekdays:
            for start_h, end_h in self.peak_schedule.windows:
                if start_h <= dt.hour < end_h:
                    return 'peak'
        return 'off_peak'


@dataclass(frozen=True)
class PricingTable:
    """Parsed pricing table mapping canonical model IDs and aliases."""

    default_model: str
    models: dict[str, ModelPricing]
    aliases: dict[str, str]


@dataclass(frozen=True)
class CostEstimate:
    """Normalized cost computation result for one usage record."""

    model_id: str
    display_name: str
    tier: str | None
    cost_cny: float | None
    cost_usd: float | None


def _parse_ts_in_offset(ts: datetime | str | None, offset_hours: int) -> datetime | None:
    if ts is None:
        return None
    tz = timezone(timedelta(hours=offset_hours))
    if isinstance(ts, datetime):
        return ts.astimezone(tz) if ts.tzinfo is not None else ts.replace(tzinfo=tz)
    text = str(ts).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    return dt.astimezone(tz) if dt.tzinfo is not None else dt.replace(tzinfo=tz)


def _parse_rate_map(raw_map: Any) -> dict[str, ModelRates]:
    if not isinstance(raw_map, dict):
        return {}
    out: dict[str, ModelRates] = {}
    for tier, entry in raw_map.items():
        if not isinstance(entry, dict):
            continue
        cw = entry.get('cache_write')
        out[str(tier)] = ModelRates(
            cache_hit=float(entry.get('cache_hit', 0.0)),
            cache_miss=float(entry.get('cache_miss', 0.0)),
            output=float(entry.get('output', 0.0)),
            cache_write=float(cw) if cw is not None else None,
        )
    return out


def _parse_peak_schedule(raw: Any) -> PeakSchedule | None:
    if not isinstance(raw, dict):
        return None
    weekdays = tuple(int(d) for d in (raw.get('weekdays') or ()))
    windows = tuple(
        (int(pair[0]), int(pair[1]))
        for pair in (raw.get('windows') or ())
        if isinstance(pair, (list, tuple)) and len(pair) == 2
    )
    if not weekdays or not windows:
        return None
    return PeakSchedule(weekdays=weekdays, windows=windows)


def _parse_table_dict(raw: dict[str, Any]) -> PricingTable:
    default_model = str(raw.get('default_model') or DEFAULT_PRICING_MODEL).strip().lower()
    models: dict[str, ModelPricing] = {}
    aliases: dict[str, str] = {}
    raw_models = raw.get('models') or {}
    if isinstance(raw_models, dict):
        for raw_id, entry in raw_models.items():
            if not isinstance(entry, dict):
                continue
            mid = str(raw_id).strip().lower()
            if not mid:
                continue
            alias_list = tuple(str(a).strip().lower() for a in (entry.get('aliases') or ()) if str(a).strip())
            spec = ModelPricing(
                model_id=mid,
                display_name=str(entry.get('display_name') or raw_id),
                cny_rates=_parse_rate_map(entry.get('cny_per_1m')),
                usd_rates=_parse_rate_map(entry.get('usd_per_1m')),
                timezone_offset_hours=int(entry.get('timezone_offset_hours', 8)),
                peak_schedule=_parse_peak_schedule(entry.get('peak_schedule')),
                aliases=alias_list,
            )
            models[mid] = spec
            aliases[mid] = mid
            for al in alias_list:
                aliases[al] = mid
    return PricingTable(default_model=default_model, models=models, aliases=aliases)


_TABLE_CACHE: dict[Path, tuple[int, PricingTable]] = {}


def load_pricing_table(table_path: Path | str | None = None) -> PricingTable:
    """Load :class:`PricingTable` from JSON, refreshing whenever the file mtime changes."""
    path = Path(table_path).resolve() if table_path is not None else DEFAULT_PRICING_TABLE_PATH.resolve()
    mtime_ns = path.stat().st_mtime_ns
    cached = _TABLE_CACHE.get(path)
    if cached is not None and cached[0] == mtime_ns:
        return cached[1]
    raw = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw, dict):
        raise ValueError(f'Invalid model pricing table JSON object in {path}')
    table = _parse_table_dict(raw)
    _TABLE_CACHE[path] = (mtime_ns, table)
    return table


def get_model_pricing(
    model: str | None = None,
    *,
    table_path: Path | str | None = None,
) -> ModelPricing:
    """Resolve *model* (or table default) from the JSON pricing table."""
    table = load_pricing_table(table_path)
    if model:
        norm = str(model).strip().lower()
        target = table.aliases.get(norm, norm)
        if target in table.models:
            return table.models[target]
    default_key = table.aliases.get(table.default_model, table.default_model)
    if default_key in table.models:
        return table.models[default_key]
    if table.models:
        return next(iter(table.models.values()))
    raise KeyError('Model pricing table defines no models')


def _compute_tier_cost(
    rates: ModelRates,
    *,
    cache_hit: float,
    cache_miss: float,
    cache_write: float,
    output: float,
) -> float:
    write_rate = rates.cache_write if rates.cache_write is not None else rates.cache_miss
    raw = (
        cache_hit * rates.cache_hit
        + cache_miss * rates.cache_miss
        + cache_write * write_rate
        + output * rates.output
    ) / 1_000_000.0
    return round(raw, 6)


def calculate_token_cost(
    *,
    input_tokens: int | float | None = None,
    output_tokens: int | float | None = None,
    cache_read_input_tokens: int | float | None = None,
    cache_creation_input_tokens: int | float | None = None,
    ts: datetime | str | None = None,
    model: str | None = None,
    table_path: Path | str | None = None,
) -> CostEstimate:
    """Compute estimated CNY and USD cost from token counts, timestamp, and price table."""
    spec = get_model_pricing(model, table_path=table_path)
    raw_tier = spec.resolve_tier(ts)
    tier_label: str | None = None if raw_tier == 'standard' else raw_tier

    if (
        input_tokens is None
        and output_tokens is None
        and cache_read_input_tokens is None
        and cache_creation_input_tokens is None
    ):
        return CostEstimate(
            model_id=spec.model_id,
            display_name=spec.display_name,
            tier=tier_label,
            cost_cny=None,
            cost_usd=None,
        )

    hit = max(0.0, float(cache_read_input_tokens or 0))
    miss = max(0.0, float(input_tokens or 0))
    write = max(0.0, float(cache_creation_input_tokens or 0))
    out = max(0.0, float(output_tokens or 0))

    cny_rates = spec.cny_rates.get(raw_tier) or next(iter(spec.cny_rates.values()), None)
    usd_rates = spec.usd_rates.get(raw_tier) or next(iter(spec.usd_rates.values()), None)

    cost_cny = (
        _compute_tier_cost(cny_rates, cache_hit=hit, cache_miss=miss, cache_write=write, output=out)
        if cny_rates is not None
        else None
    )
    cost_usd = (
        _compute_tier_cost(usd_rates, cache_hit=hit, cache_miss=miss, cache_write=write, output=out)
        if usd_rates is not None
        else None
    )
    return CostEstimate(
        model_id=spec.model_id,
        display_name=spec.display_name,
        tier=tier_label,
        cost_cny=cost_cny,
        cost_usd=cost_usd,
    )
