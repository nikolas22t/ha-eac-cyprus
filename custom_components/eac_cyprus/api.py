"""Client for the EAC DSO meter-reading portal (meterreading-dso.eac.com.cy)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
import io
import json
import logging
import math
import time
from typing import Any
import zipfile
from zoneinfo import ZoneInfo

import aiohttp

from .const import FALLBACK_RATES, PORTAL, RATES_URL, TOKEN_REUSE, TZ_NAME

_LOGGER = logging.getLogger(__name__)
TZ = ZoneInfo(TZ_NAME)
UTC = ZoneInfo("UTC")
MAX_DOWNLOAD_BYTES = 25 * 1024 * 1024
MAX_RATES_BYTES = 1024 * 1024
MAX_UNPACKED_BYTES = 250 * 1024 * 1024
MAX_RATE = 2.0  # €/kWh; anything above is a broken answer, not a price


class EacError(Exception):
    """Generic EAC portal error."""


class EacAuthError(EacError):
    """Wrong e-mail or password."""


class EacForbiddenError(EacAuthError):
    """HTTP 403: a rejected login, or the portal temporarily refusing us."""


class EacFormatError(EacError):
    """The report does not contain the expected sheet."""


@dataclass
class ServicePoint:
    """A supply (premise) on the account."""

    id: str
    address: str


@dataclass
class Readings:
    """Hourly kWh (UTC hour start -> kWh) for consumption (import) and generation (export)."""

    imported: dict[datetime, float] = field(default_factory=dict)
    exported: dict[datetime, float] = field(default_factory=dict)


async def _read_limited(resp: aiohttp.ClientResponse, limit: int) -> bytes:
    """Read a response body, giving up as soon as it is larger than `limit` bytes."""
    body = bytearray()
    async for chunk in resp.content.iter_chunked(65536):
        body += chunk
        if len(body) > limit:
            raise EacError("The response is too large")
    return bytes(body)


class EacClient:
    """Minimal async client for the EAC portal."""

    def __init__(self, session: aiohttp.ClientSession, email: str, password: str) -> None:
        self._session = session
        self._email = email
        self._password = password
        self._jwt: str | None = None
        self._jwt_time = 0.0

    async def _request(self, method: str, path: str, timeout: int, **kwargs: Any) -> bytes:
        """Send one request and return the body; every failure becomes an EacError."""
        try:
            async with self._session.request(
                method, f"{PORTAL}/{path}", timeout=aiohttp.ClientTimeout(total=timeout),
                allow_redirects=False,  # a redirect would resend the password to wherever it points
                **kwargs,
            ) as resp:
                if resp.status == 401:
                    raise EacAuthError(f"{path}: HTTP 401")
                if resp.status == 403:
                    raise EacForbiddenError(f"{path}: HTTP 403")
                if resp.status != 200:
                    raise EacError(f"{path}: HTTP {resp.status}")
                return await _read_limited(resp, MAX_DOWNLOAD_BYTES)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise EacError(f"Cannot reach EAC portal: {err or type(err).__name__}") from err

    async def login(self) -> None:
        """Log in and keep the JWT."""
        self._jwt = None
        raw = await self._request("POST", "login", 60, json={"email": self._email, "password": self._password})
        try:
            jwt = json.loads(raw)["jwt"]
        except (ValueError, KeyError, TypeError) as err:
            raise EacError("Login: unexpected response from the EAC portal") from err
        if not isinstance(jwt, str) or not jwt:
            raise EacError("Login: unexpected response from the EAC portal")
        self._jwt = jwt
        self._jwt_time = time.monotonic()

    async def ensure_login(self) -> None:
        """Log in unless the current token is recent enough to use again."""
        if not self._jwt or time.monotonic() - self._jwt_time > TOKEN_REUSE.total_seconds():
            await self.login()

    def forget_token(self) -> None:
        """Make the next `ensure_login` log in again."""
        self._jwt = None

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._jwt}"}

    async def service_points(self) -> list[ServicePoint]:
        """Return the supplies registered on the account."""
        if not self._jwt:
            await self.login()
        raw = await self._request("GET", "servicePoints", 60, headers=self._headers())
        try:
            return [ServicePoint(sp["id"], sp.get("address") or "") for sp in json.loads(raw)]
        except (ValueError, KeyError, TypeError, AttributeError) as err:
            raise EacError("servicePoints: unexpected response from the EAC portal") from err

    async def download_xlsx(self, sp_id: str, days: int, until: datetime | None = None) -> bytes:
        """Download the 'readings & consumption' report (XLSX) for `days` days ending `until` (default now)."""
        if not self._jwt:
            await self.login()
        now = (until or datetime.now(TZ)).replace(hour=12, minute=0, second=0, microsecond=0)

        def iso(d: datetime) -> str:
            return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")

        body = {"spId": sp_id, "dateFrom": iso(now - timedelta(days=days)), "dateTo": iso(now)}
        data = await self._request("POST", "report/scalarinterval/xlsx", 180, json=body, headers=self._headers())
        if data[:2] != b"PK":
            raise EacError("EAC did not return an XLSX file")
        return data


def parse_xlsx(data: bytes) -> Readings:
    """Parse the interval sheet: 30-minute kWh, timestamp = end of interval (local time)."""
    import openpyxl  # noqa: PLC0415 - heavy import, done in the executor

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(i.file_size for i in archive.infolist()) > MAX_UNPACKED_BYTES:
                raise EacError("The EAC report is too large")
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError) as err:
        raise EacError(f"Cannot read the EAC report: {err}") from err
    sheet = next((ws for ws in wb.worksheets if ws.title.lower().startswith("interval")), None)
    if sheet is None:
        raise EacFormatError("The EAC report has no interval sheet")
    out = Readings()
    imp: dict[datetime, float] = defaultdict(float)
    exp: dict[datetime, float] = defaultdict(float)
    intervals: dict[datetime, int] = defaultdict(int)
    repeated: set[datetime] = set()
    for row in sheet.iter_rows(values_only=True):
        if len(row) < 3 or not isinstance(row[1], str) or not isinstance(row[2], (int, float)):
            continue
        try:
            end = datetime.strptime(row[1], "%d.%m.%Y %H:%M:%S").replace(tzinfo=TZ)
        except ValueError:
            continue
        if end.utcoffset() != end.replace(fold=1).utcoffset() and end.replace(fold=1).dst() == timedelta(0):
            # autumn clock change: the same local time appears twice, the second one is winter time
            if end in repeated:
                end = end.replace(fold=1)
            else:
                repeated.add(end)
        hour = (end.astimezone(UTC) - timedelta(minutes=30)).replace(minute=0, second=0)
        intervals[hour] += 1
        imp[hour] += float(row[2])
        if len(row) > 3 and isinstance(row[3], (int, float)):
            exp[hour] += float(row[3])
    if imp and intervals[first := min(imp)] < 2:
        # the report can start half-way through an hour; never replace a full hour with half of it
        del imp[first]
        exp.pop(first, None)
    out.imported = dict(sorted(imp.items()))
    out.exported = dict(sorted(exp.items()))
    return out


def check_rates(data: Any) -> tuple[dict[str, float], bool]:
    """Validate a tariff breakdown. Missing or implausible prices use the fallback and make it not live."""
    if not isinstance(data, dict):
        return dict(FALLBACK_RATES), False
    rates: dict[str, float] = {}
    live = True
    for key, fallback in FALLBACK_RATES.items():
        try:
            value = float(data[key])
        except (KeyError, TypeError, ValueError):
            value = math.nan
        # the fuel adjustment can be a discount; every other price is positive or zero
        low = -MAX_RATE if key == "fuelAdjustment" else 0.0
        if not low <= value <= MAX_RATE:  # also false for NaN
            _LOGGER.warning("Electricity rates API: missing or implausible %s, using the fallback price", key)
            value, live = fallback, False
        rates[key] = value
    return rates, live


async def fetch_rates(session: aiohttp.ClientSession, tariff: str) -> tuple[dict[str, float], bool]:
    """Current tariff breakdown (€/kWh excl. VAT). Returns (rates, live)."""
    try:
        async with session.get(
            RATES_URL, params={"tariffCode": tariff}, timeout=aiohttp.ClientTimeout(total=30),
            headers={"User-Agent": "home-assistant-eac-cyprus"},
        ) as resp:
            resp.raise_for_status()
            data = json.loads(await _read_limited(resp, MAX_RATES_BYTES))["breakdown"]
    except (EacError, aiohttp.ClientError, KeyError, TypeError, ValueError, TimeoutError) as err:
        _LOGGER.warning("Electricity rates API unavailable, using fallback prices: %s", err or type(err).__name__)
        return dict(FALLBACK_RATES), False
    return check_rates(data)
