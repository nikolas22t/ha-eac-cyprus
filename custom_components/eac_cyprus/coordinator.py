"""Data update coordinator: downloads EAC readings, imports statistics, estimates the bill."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
import logging

from homeassistant.components.recorder import get_instance
from homeassistant.components.recorder.models import (
    StatisticData,
    StatisticMeanType,
    StatisticMetaData,
)
from homeassistant.components.recorder.statistics import (
    async_add_external_statistics,
    get_last_statistics,
    statistics_during_period,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, UnitOfEnergy
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_create_clientsession, async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    TZ,
    UTC,
    EacAuthError,
    EacClient,
    EacError,
    EacForbiddenError,
    EacFormatError,
    Readings,
    fetch_rates,
    parse_xlsx,
)
from .billing import (
    Bill,
    billing_period,
    changed_statistics,
    daily_totals,
    estimate,
    hourly_profile,
    kwh_prices,
    monthly_totals,
    period_history,
    project,
    sum_between,
)
from .const import (
    CONF_BILLING_DAY,
    CONF_BILLING_MONTHS,
    CONF_CREDIT_DATE,
    CONF_CREDIT_KWH,
    CONF_FIXED_FEES,
    CONF_SCAN_HOURS,
    CONF_SERVICE_POINT,
    CONF_STALE_DAYS,
    CONF_TARIFF,
    CONF_VAT,
    DAILY_DAYS,
    DEFAULT_BILLING_DAY,
    DEFAULT_BILLING_MONTHS,
    DEFAULT_FIXED_FEES,
    DEFAULT_SCAN_HOURS,
    DEFAULT_STALE_DAYS,
    DEFAULT_TARIFF,
    DEFAULT_VAT,
    DOMAIN,
    FULL_HISTORY_YEARS,
    HISTORY_DAYS,
    MONTHS_KEPT,
    PROFILE_DAYS,
    RATES_INTERVAL,
    RECENT_DAYS,
    REFRESH_DAYS,
    REFRESH_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)
# A refused login (HTTP 403) can be a temporary block: ask for the password again only after this many
# refusals in a row, spread over at least this long (Home Assistant retries a failed setup within seconds).
MAX_FORBIDDEN = 3
MIN_FORBIDDEN_TIME = timedelta(minutes=5)
KINDS = (("consumption", "EAC grid consumption"), ("export", "EAC grid export"),
         ("cost", "EAC grid cost"), ("compensation", "EAC grid compensation"))


@dataclass
class EacData:
    """What the sensors and cards show."""

    period_start: datetime
    period_end: datetime
    data_until: datetime | None
    bill: Bill
    projected_total: float
    import_price: float
    export_credit: float
    rates: dict[str, float]
    rates_live: bool
    last_day: str | None
    last_day_import: float | None
    last_day_export: float | None
    fixed_fees: float
    fetched_at: datetime
    lag_hours: float | None
    stale: bool
    daily: list = field(default_factory=list)
    monthly: list = field(default_factory=list)
    periods: list = field(default_factory=list)
    profile: list = field(default_factory=list)
    last_bill: dict | None = None
    days_in_period: int = 0
    days_elapsed: float = 0.0


class EacCoordinator(DataUpdateCoordinator[EacData]):
    """Fetch readings every few hours (EAC publishes them hours to a day late)."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        hours = float(entry.options.get(CONF_SCAN_HOURS, DEFAULT_SCAN_HOURS))
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=timedelta(hours=hours))
        self.sp_id: str = entry.data[CONF_SERVICE_POINT]
        # own session, so portal cookies are never shared between accounts
        self.client = EacClient(async_create_clientsession(hass), entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
        self._first_run = True
        self._lock = asyncio.Lock()  # one download/import at a time
        self._live_rates: dict[str, float] | None = None
        self._live_rates_at: datetime | None = None
        self._costs_pending = True  # the full window still has to be written with real prices
        self._refreshed_at: datetime | None = None  # last download of REFRESH_DAYS or more
        self._anchor_warned = False
        # hourly readings kept in memory between polls (UTC hour -> kWh)
        self._imp: dict[datetime, float] = {}
        self._exp: dict[datetime, float] = {}

    def stat_id(self, kind: str) -> str:
        """External statistic id, e.g. eac_cyprus:123456789012_consumption."""
        return f"{DOMAIN}:{self.sp_id}_{kind}"

    def _opt(self, key: str, default):
        return self.config_entry.options.get(key, self.config_entry.data.get(key, default))

    # ------------------------------------------------------------------ polling
    async def _download(self, days: int, until: datetime | None = None, retry: bool = True) -> Readings:
        """Download a report, logging in only when needed. A rejected token is replaced once."""
        try:
            await self.client.ensure_login()
        except EacForbiddenError as err:
            if self._really_forbidden():
                raise ConfigEntryAuthFailed(str(err)) from err
            raise UpdateFailed(str(err)) from err
        except EacAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except EacError as err:
            raise UpdateFailed(str(err)) from err
        self._refusals.pop(self.config_entry.entry_id, None)
        try:
            raw = await self.client.download_xlsx(self.sp_id, days, until)
            return await self.hass.async_add_executor_job(parse_xlsx, raw)
        except EacFormatError:
            raise
        except EacAuthError as err:
            self.client.forget_token()  # it may have been revoked: log in again next time
            if retry:
                return await self._download(days, until, retry=False)
            raise UpdateFailed(str(err)) from err
        except EacError as err:
            raise UpdateFailed(str(err)) from err

    @property
    def _refusals(self) -> dict[str, tuple[int, datetime]]:
        """Refused logins per entry; kept in hass.data because every setup retry makes a new coordinator."""
        return self.hass.data.setdefault(f"{DOMAIN}_refusals", {})

    def _really_forbidden(self) -> bool:
        """Count a refused login; True once it no longer looks temporary."""
        now = datetime.now(UTC)
        count, since = self._refusals.get(self.config_entry.entry_id, (0, now))
        self._refusals[self.config_entry.entry_id] = (count + 1, since)
        return count + 1 >= MAX_FORBIDDEN and now - since >= MIN_FORBIDDEN_TIME

    async def _wait_for_recorder(self) -> None:
        """Let queued statistics reach the database before reading them back.

        Not while Home Assistant starts: the recorder only works through its queue after that.
        """
        if self.hass.state is CoreState.running:
            await get_instance(self.hass).async_block_till_done()

    async def _rates(self) -> tuple[dict[str, float], bool]:
        """Current prices, else the last live ones, else the built-in fallback. Returns (rates, live)."""
        now = datetime.now(UTC)
        if self._live_rates and self._live_rates_at and now - self._live_rates_at < RATES_INTERVAL:
            return self._live_rates, True
        rates, live = await fetch_rates(async_get_clientsession(self.hass), self._opt(CONF_TARIFF, DEFAULT_TARIFF))
        if live:
            self._live_rates = rates
            self._live_rates_at = now
        return (self._live_rates or rates), live

    async def _async_update_data(self) -> EacData:
        async with self._lock:
            return await self._update()

    def _has_recent_history(self) -> bool:
        """True if the recorder already holds readings that a REFRESH_DAYS download connects to."""
        oldest = (datetime.now(UTC) - timedelta(days=REFRESH_DAYS - 2)).timestamp()
        for kind in ("consumption", "export"):
            sid = self.stat_id(kind)
            last = get_last_statistics(self.hass, 1, sid, True, {"sum"}).get(sid)
            if not last or last[0]["start"] < oldest:
                return False
        return True

    async def _days_to_download(self) -> int:
        """How much to download now."""
        if self._first_run:
            known = await get_instance(self.hass).async_add_executor_job(self._has_recent_history)
            return REFRESH_DAYS if known else HISTORY_DAYS
        if not self._imp:
            return HISTORY_DAYS
        now = datetime.now(TZ)
        until = next(reversed(self._imp)) + timedelta(hours=1)
        if self._refreshed_at is None or now - self._refreshed_at >= REFRESH_INTERVAL:
            days = REFRESH_DAYS
        else:
            days = RECENT_DAYS
        return min(HISTORY_DAYS, max(days, (now - until).days + RECENT_DAYS))

    async def _update(self) -> EacData:
        days = await self._days_to_download()
        try:
            readings = await self._download(days)
        except EacFormatError as err:
            raise UpdateFailed(str(err)) from err
        if days >= REFRESH_DAYS:
            self._refreshed_at = datetime.now(TZ)
        await self._wait_for_recorder()
        if self._first_run:
            await get_instance(self.hass).async_add_executor_job(self._load_history)
        self._imp.update(readings.imported)
        self._exp.update(readings.exported)
        self._imp = dict(sorted(self._imp.items()))
        self._exp = dict(sorted(self._exp.items()))
        rates, live = await self._rates()
        p_imp, p_exp = kwh_prices(rates, self._vat)
        await self._import_energy(readings.imported, readings.exported)
        if not self._live_rates:
            _LOGGER.warning("No live electricity prices yet: cost statistics are not updated")
        elif self._costs_pending:
            # hours saved earlier without a cost are included
            first = datetime.now(UTC) - timedelta(days=HISTORY_DAYS)
            await self._import_costs({h: v for h, v in self._imp.items() if h >= first},
                                     {h: v for h, v in self._exp.items() if h >= first}, p_imp, p_exp)
            self._costs_pending = not self._imp
        else:
            await self._import_costs(readings.imported, readings.exported, p_imp, p_exp)
        self._first_run = False
        return await self.hass.async_add_executor_job(self._build, rates, live, p_imp, p_exp)

    def _load_history(self) -> None:
        """Reload the readings already in the recorder, so credit and past bills survive a restart."""
        start = datetime.now(UTC) - timedelta(days=366 * FULL_HISTORY_YEARS)
        ids = {self.stat_id("consumption"): self._imp, self.stat_id("export"): self._exp}
        rows = statistics_during_period(self.hass, start, None, set(ids), "hour", None, {"state"})
        for sid, target in ids.items():
            for row in rows.get(sid, []):
                if row.get("state") is not None:
                    target[datetime.fromtimestamp(row["start"], UTC)] = float(row["state"])

    async def async_import_full_history(self) -> dict:
        """Download everything the portal has (year by year) and correct all statistics."""
        async with self._lock:
            return await self._import_full_history()

    async def _import_full_history(self) -> dict:
        rates, live = await self._rates()
        if not self._live_rates:
            raise HomeAssistantError(
                "Electricity prices are not available now; full history not imported. Try again later"
            )
        imp: dict[datetime, float] = {}
        exp: dict[datetime, float] = {}
        until = datetime.now(TZ)
        for _ in range(FULL_HISTORY_YEARS):
            try:
                r = await self._download(366, until)
            except EacFormatError as err:
                if imp:  # a year before the first reading may have no interval sheet
                    break
                raise UpdateFailed(str(err)) from err
            if not r.imported:
                break
            # the years overlap: keep the newer download, the older one can end half-way through an hour
            imp = {**r.imported, **imp}
            exp = {**r.exported, **exp}
            until -= timedelta(days=365)
        imp, exp = dict(sorted(imp.items())), dict(sorted(exp.items()))
        if not imp:
            return {"hours": 0}
        p_imp, p_exp = kwh_prices(rates, self._vat)
        await self._wait_for_recorder()
        await self._import_energy(imp, exp)
        await self._import_costs(imp, exp, p_imp, p_exp)
        self._refreshed_at = datetime.now(TZ)
        self._imp.update(imp)
        self._exp.update(exp)
        self._imp = dict(sorted(self._imp.items()))
        self._exp = dict(sorted(self._exp.items()))
        self._costs_pending = False
        self.async_set_updated_data(await self.hass.async_add_executor_job(self._build, rates, live, p_imp, p_exp))
        first = next(iter(imp)).astimezone(TZ).date().isoformat()
        return {"hours": len(imp), "from": first, "import_kwh": round(sum(imp.values()), 1),
                "export_kwh": round(sum(exp.values()), 1)}

    async def _import_energy(self, imp, exp) -> None:
        await self._import(imp, "consumption", UnitOfEnergy.KILO_WATT_HOUR, 1.0)
        await self._import(exp, "export", UnitOfEnergy.KILO_WATT_HOUR, 1.0)

    async def _import_costs(self, imp, exp, p_imp: float, p_exp: float) -> None:
        await self._import(imp, "cost", "EUR", p_imp)
        await self._import(exp, "compensation", "EUR", p_exp)

    async def _import(self, hours: dict[datetime, float], kind: str, unit: str, factor: float) -> None:
        """Write the hourly values that changed as an external statistic, continuing the running sum."""
        if not hours:
            return
        sid = self.stat_id(kind)
        first = next(iter(hours))
        total, stored = await get_instance(self.hass).async_add_executor_job(self._stored, sid, first)
        rows = changed_statistics({hour: value * factor for hour, value in hours.items()}, stored, total)
        if not rows:
            return
        stats = [StatisticData(start=hour, state=value, sum=running) for hour, value, running in rows]
        meta = StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=dict(KINDS)[kind],
            source=DOMAIN,
            statistic_id=sid,
            unit_class="energy" if unit == UnitOfEnergy.KILO_WATT_HOUR else None,
            unit_of_measurement=unit,
        )
        async_add_external_statistics(self.hass, meta, stats)

    def _stored(self, sid: str, first: datetime) -> tuple[float, dict[datetime, tuple[float, float]]]:
        """Running sum of `sid` just before `first` (0 if none) and its (value, sum) rows from `first` on."""
        total = 0.0
        for start in (first - timedelta(days=2), first - timedelta(days=60), datetime.fromtimestamp(0, UTC)):
            before = statistics_during_period(self.hass, start, first, {sid}, "hour", None, {"sum"}).get(sid)
            if before:
                total = float(before[-1]["sum"] or 0)
                break
        rows = statistics_during_period(self.hass, first, None, {sid}, "hour", None, {"state", "sum"}).get(sid, [])
        return total, {
            datetime.fromtimestamp(row["start"], UTC): (float(row["state"] or 0), float(row["sum"] or 0))
            for row in rows
        }

    @property
    def _vat(self) -> float:
        """VAT as a fraction."""
        return float(self._opt(CONF_VAT, DEFAULT_VAT)) / 100

    # ------------------------------------------------------------------ figures
    def _credit_start(self, day: int, months: str) -> tuple[datetime | None, float]:
        """Where to start chaining credit units: the configured anchor, else the oldest full period."""
        anchor = self._opt(CONF_CREDIT_DATE, None)
        if anchor:
            try:
                d = date.fromisoformat(str(anchor))
                start, _ = billing_period(datetime(d.year, d.month, d.day, 12, tzinfo=TZ), day, months)
                if not self._anchor_warned and self._imp and start < next(iter(self._imp)):
                    self._anchor_warned = True
                    _LOGGER.warning(
                        "Known credit starts on %s but readings start on %s, so credit units are not reliable. "
                        "Run eac_cyprus.import_full_history or use a newer bill",
                        start.date(), next(iter(self._imp)).astimezone(TZ).date(),
                    )
                return start, float(self._opt(CONF_CREDIT_KWH, 0) or 0)
            except ValueError:
                _LOGGER.warning("Ignoring invalid credit anchor date %s", anchor)
        if not self._imp:
            return None, 0.0
        oldest = next(iter(self._imp)).astimezone(TZ)
        p_start, p_end = billing_period(oldest, day, months)
        return (p_start if p_start >= oldest else p_end), 0.0

    def _build(self, rates: dict[str, float], live: bool, p_imp: float, p_exp: float) -> EacData:
        r_imp, r_exp = self._imp, self._exp
        day = int(self._opt(CONF_BILLING_DAY, DEFAULT_BILLING_DAY))
        months = self._opt(CONF_BILLING_MONTHS, DEFAULT_BILLING_MONTHS)
        fees = float(self._opt(CONF_FIXED_FEES, DEFAULT_FIXED_FEES))
        now = datetime.now(TZ)
        start, end = billing_period(now, day, months)

        periods: list[dict] = []
        credit = 0.0
        c_start, c0 = self._credit_start(day, months)
        if c_start is not None and c_start <= start:
            periods, credit = period_history(r_imp, r_exp, day, months, c_start, start, c0, rates, fees,
                                             self._vat)

        bill = estimate(sum_between(r_imp, start, end), sum_between(r_exp, start, end), credit, rates, fees, self._vat)
        data_until = (max(r_imp) + timedelta(hours=1)).astimezone(TZ) if r_imp else None
        frac = ((data_until - start) / (end - start)) if data_until and data_until > start else 0
        projected = project(bill, frac, rates, fees, self._vat).total

        last_day = last_imp = last_exp = None
        profile: list = []
        if data_until:
            d_end = data_until.replace(hour=0, minute=0, second=0, microsecond=0)
            d_start = d_end - timedelta(days=1)
            last_day = d_start.date().isoformat()
            last_imp = round(sum_between(r_imp, d_start, d_end), 2)
            last_exp = round(sum_between(r_exp, d_start, d_end), 2)
            profile = hourly_profile(r_imp, r_exp, TZ, d_end, PROFILE_DAYS)

        lag = (now - data_until).total_seconds() / 3600 if data_until else None
        stale_days = float(self._opt(CONF_STALE_DAYS, DEFAULT_STALE_DAYS))
        return EacData(
            period_start=start, period_end=end, data_until=data_until, bill=bill, projected_total=projected,
            import_price=p_imp, export_credit=p_exp, rates=rates, rates_live=live, last_day=last_day,
            last_day_import=last_imp, last_day_export=last_exp, fixed_fees=fees, fetched_at=now,
            lag_hours=round(lag, 1) if lag is not None else None,
            stale=lag is None or lag > stale_days * 24,
            daily=daily_totals(r_imp, r_exp, TZ, DAILY_DAYS),
            monthly=monthly_totals(r_imp, r_exp, TZ, MONTHS_KEPT),
            periods=periods[:12],
            profile=profile,
            last_bill=periods[0] if periods else None,
            days_in_period=(end - start).days,
            days_elapsed=round(max(0.0, (now - start).total_seconds() / 86400), 1),
        )
