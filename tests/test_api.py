"""Portal client, report parsing and price checks (no Home Assistant needed)."""
import asyncio, importlib, io, json, pathlib, sys, types
from datetime import datetime, timedelta

import aiohttp, openpyxl, pytest

ROOT = pathlib.Path(__file__).parents[1] / "custom_components" / "eac_cyprus"
if "eac_cyprus" not in sys.modules:
    pkg = types.ModuleType("eac_cyprus"); pkg.__path__ = [str(ROOT)]; sys.modules["eac_cyprus"] = pkg
api = importlib.import_module("eac_cyprus.api")
const = importlib.import_module("eac_cyprus.const")


def report(rows, title="Interval"):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = title
    for r in rows:
        ws.append(r)
    buf = io.BytesIO(); wb.save(buf); return buf.getvalue()


def half_hours(start, n):
    """n rows of 1 kWh import / 2 kWh export; `start` is UTC, labels are local interval ends."""
    return [["m", (start + timedelta(minutes=30 * k)).astimezone(api.TZ).strftime("%d.%m.%Y %H:%M:%S"), 1.0, 2.0]
            for k in range(1, n + 1)]


@pytest.mark.parametrize("day", [(2026, 10, 24), (2026, 3, 28), (2026, 6, 1)])  # autumn, spring, ordinary
def test_every_hour_is_complete(day):
    start = datetime(*day, 20, tzinfo=api.UTC)
    r = api.parse_xlsx(report(half_hours(start, 24)))
    assert r.imported == {start + timedelta(hours=h): 2.0 for h in range(12)}
    assert set(r.exported.values()) == {4.0} and list(r.exported) == list(r.imported)


def test_half_first_hour_is_dropped():
    start = datetime(2026, 6, 1, 8, 30, tzinfo=api.UTC)
    r = api.parse_xlsx(report(half_hours(start, 3)))
    assert r.imported == {datetime(2026, 6, 1, 9, tzinfo=api.UTC): 2.0}


def test_bad_reports():
    with pytest.raises(api.EacFormatError):
        api.parse_xlsx(report([], title="Other"))
    with pytest.raises(api.EacError):
        api.parse_xlsx(b"PK not a zip")


def test_check_rates():
    good = {"electricityGeneration": 0.17, "networkUsage": 0.04, "fuelAdjustment": -0.01,
            "publicServiceObligation": 0.0005, "resEsFund": 0.005}
    assert api.check_rates(good) == (good, True)
    for bad in (-99, 50, float("nan"), float("inf"), None, "x"):
        rates, live = api.check_rates({**good, "electricityGeneration": bad})
        assert not live and rates["electricityGeneration"] == const.FALLBACK_RATES["electricityGeneration"]
    for bad in (None, [], {}):
        assert api.check_rates(bad) == (const.FALLBACK_RATES, False)


class FakeSession:
    """Answers every request with one status/body, or raises."""

    def __init__(self, status=200, body=b"", error=None):
        self.status, self.body, self.error = status, body, error

    def request(self, *args, **kwargs):
        assert kwargs["allow_redirects"] is False
        return self

    def get(self, *args, **kwargs):
        return self

    async def __aenter__(self):
        if self.error:
            raise self.error
        async def chunks(size):
            yield self.body
        return types.SimpleNamespace(status=self.status, raise_for_status=lambda: None, content=types.SimpleNamespace(iter_chunked=chunks))

    async def __aexit__(self, *args):
        return False


@pytest.mark.parametrize(("session", "error"), [
    (FakeSession(307), api.EacError),
    (FakeSession(401), api.EacAuthError),
    (FakeSession(403), api.EacForbiddenError),
    (FakeSession(500), api.EacError),
    (FakeSession(body=b"<html>"), api.EacError),
    (FakeSession(body=b"{}"), api.EacError),
    (FakeSession(body=b"[]"), api.EacError),
    (FakeSession(error=TimeoutError()), api.EacError),
    (FakeSession(error=aiohttp.ClientConnectionError("down")), api.EacError),
    (FakeSession(body=b"x" * (api.MAX_DOWNLOAD_BYTES + 1)), api.EacError),
])
def test_login_failures(session, error):
    with pytest.raises(api.EacError) as caught:
        asyncio.run(api.EacClient(session, "a", "b").login())
    assert type(caught.value) is error


def test_login_ok():
    client = api.EacClient(FakeSession(body=json.dumps({"jwt": "t"}).encode()), "a", "b")
    asyncio.run(client.login())
    assert client._headers() == {"Authorization": "Bearer t"}


def test_fetch_rates():
    good = dict(const.FALLBACK_RATES, electricityGeneration=0.2)
    ok = FakeSession(body=json.dumps({"breakdown": good}).encode())
    assert asyncio.run(api.fetch_rates(ok, "01")) == (good, True)
    for bad in (FakeSession(body=b" " * (api.MAX_RATES_BYTES + 1)), FakeSession(body=b"[]"), FakeSession(body=b"<html>"),
                FakeSession(error=TimeoutError())):
        assert asyncio.run(api.fetch_rates(bad, "01")) == (const.FALLBACK_RATES, False)


def test_token_is_reused():
    client = api.EacClient(FakeSession(body=json.dumps({"jwt": "t"}).encode()), "a", "b")
    logins, real = [], client.login
    async def login():
        logins.append(1); await real()
    client.login = login
    async def scenario():
        await client.ensure_login(); await client.ensure_login()
        assert len(logins) == 1
        client.forget_token(); await client.ensure_login()
        assert len(logins) == 2
        client._jwt_time -= const.TOKEN_REUSE.total_seconds() + 1; await client.ensure_login()
        assert len(logins) == 3
    asyncio.run(scenario())
