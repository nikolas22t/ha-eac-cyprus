"""Billing logic checked against real EAC bills (no Home Assistant needed)."""
import importlib.util, pathlib, sys, types
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = pathlib.Path(__file__).parents[1] / "custom_components" / "eac_cyprus"
pkg = types.ModuleType("eac_cyprus"); pkg.__path__ = [str(ROOT)]; sys.modules["eac_cyprus"] = pkg
def load(name):
    spec = importlib.util.spec_from_file_location(f"eac_cyprus.{name}", ROOT / f"{name}.py")
    m = importlib.util.module_from_spec(spec); sys.modules[spec.name] = m; spec.loader.exec_module(m); return m
load("const"); billing = load("billing")
TZ = ZoneInfo("Europe/Nicosia")

def test_bill_24_07_to_24_09_2026():  # €135.48: 1306 in, 940 out, 95 credit, fuel 0.067552
    r = {"electricityGeneration": 0.1789, "networkUsage": 0.0393, "fuelAdjustment": 0.067552,
         "publicServiceObligation": 0.00051, "resEsFund": 0.005}
    b = billing.estimate(1306, 940, 95, r, 8.94, 0.05)
    assert round(b.net) == 271 and abs(b.total - 135.48) < 0.05

def test_bill_27_05_to_24_07_2026():  # €49.69: export > import → only network, 95 carried forward
    r = {"electricityGeneration": 0.1789, "networkUsage": 0.0393, "fuelAdjustment": 0.05,
         "publicServiceObligation": 0.00051, "resEsFund": 0.005}
    b = billing.estimate(964, 972, 87, r, 8.94, 0.05)
    assert b.net == 0 and round(b.credit_out) == 95 and abs(b.total - 49.69) < 0.05

def test_bill_03_08_to_02_10_2026():  # €152.81 (other house)
    r = {"electricityGeneration": 0.1789, "networkUsage": 0.0393, "fuelAdjustment": 0.080151,
         "publicServiceObligation": 0.00051, "resEsFund": 0.005}
    assert abs(billing.estimate(1165, 823, 0, r, 8.94, 0.05).total - 152.81) < 0.05

def test_projection_applies_credit_once():
    r = {"electricityGeneration": 0.1789, "networkUsage": 0.0393, "fuelAdjustment": 0.08,
         "publicServiceObligation": 0.00051, "resEsFund": 0.005}
    # (import, export, credit) half-way through: credit covers all, part, or none of the usage; net exporter
    for imp, exp, credit in ((400, 0, 500), (600, 0, 500), (600, 200, 0), (300, 500, 50)):
        half = billing.estimate(imp, exp, credit, r, 8.94, 0.05)
        full = billing.estimate(2 * imp, 2 * exp, credit, r, 8.94, 0.05)
        assert abs(billing.project(half, 0.5, r, 8.94, 0.05).total - full.total) < 1e-9
    half = billing.estimate(400, 0, 500, r, 8.94, 0.05)
    assert round(billing.project(half, 0.5, r, 8.94, 0.05).total, 2) == 125.88
    assert billing.project(half, 1.0, r, 8.94, 0.05) == half
    for early in (0, 0.02):
        assert billing.project(half, early, r, 8.94, 0.05) == half


def test_periods():
    p = billing.billing_period
    assert p(datetime(2026, 11, 7, tzinfo=TZ), 24, "odd")[0].date().isoformat() == "2026-09-24"
    assert p(datetime(2026, 11, 7, tzinfo=TZ), 3, "even")[0].date().isoformat() == "2026-10-03"
    assert p(datetime(2027, 1, 5, tzinfo=TZ), 3, "even")[0].date().isoformat() == "2026-12-03"
    s, e = p(datetime(2026, 12, 1, tzinfo=TZ), 24, "odd")
    assert (s.date().isoformat(), e.date().isoformat()) == ("2026-11-24", "2027-01-24")


def test_aggregations_and_periods():
    from datetime import timedelta
    UTC = ZoneInfo("UTC")
    start = datetime(2026, 5, 24, tzinfo=TZ)
    imp, exp = {}, {}
    h = start.astimezone(UTC)
    while h < datetime(2026, 9, 24, tzinfo=TZ):
        imp[h] = 1.0
        exp[h] = 2.0 if 9 <= h.astimezone(TZ).hour < 15 else 0.0
        h += timedelta(hours=1)
    d = billing.daily_totals(imp, exp, TZ, 5)
    assert len(d) == 5 and d[-1][1] == 24.0 and d[-1][2] == 12.0
    m = billing.monthly_totals(imp, exp, TZ, 3)
    assert [x[0] for x in m] == ["2026-07", "2026-08", "2026-09"]
    p = billing.hourly_profile(imp, exp, TZ, datetime(2026, 9, 24, tzinfo=TZ), 30)
    assert p[12][2] == 2.0 and p[3][2] == 0.0 and p[0][1] == 1.0
    r = {"electricityGeneration": 0.1789, "networkUsage": 0.0393, "fuelAdjustment": 0.08,
         "publicServiceObligation": 0.00051, "resEsFund": 0.005}
    periods, credit = billing.period_history(imp, exp, 24, "odd", start, datetime(2026, 9, 24, tzinfo=TZ), 0, r, 8.94, 0.05)
    assert len(periods) == 2 and periods[0]["start"] == "2026-07-24" and periods[1]["start"] == "2026-05-24"
    assert credit == 0  # 12 out vs 24 in per day: no credit
    assert periods[1]["billable"] == periods[1]["import"] - periods[1]["export"]


def test_vat_is_applied():
    r = {"electricityGeneration": 0.1, "networkUsage": 0, "fuelAdjustment": 0, "publicServiceObligation": 0, "resEsFund": 0}
    assert abs(billing.estimate(100, 0, 0, r, 10, 0.19).total - 23.8) < 1e-9
    assert abs(billing.kwh_prices(r, 0.19)[0] - 0.119) < 1e-9


def test_changed_statistics():
    from datetime import timedelta
    t0 = datetime(2026, 12, 1, tzinfo=ZoneInfo("UTC"))
    h = lambda n: t0 + timedelta(hours=n)
    first = billing.changed_statistics({h(n): 1.0 for n in range(10)}, {}, 5.0)
    assert [r[2] for r in first] == [6.0 + n for n in range(10)]
    stored = {hour: (value, total) for hour, value, total in first}
    # nothing new: nothing written
    assert billing.changed_statistics({h(n): 1.0 for n in range(10)}, stored, 5.0) == []
    # a new hour: only that row
    assert billing.changed_statistics({h(10): 1.0}, stored, 5.0) == [(h(10), 1.0, 16.0)]
    # hour 2 corrected by a report that ends early: every later sum moves, no negative step
    rows = billing.changed_statistics({**{h(n): 1.0 for n in range(8)}, h(2): 3.0}, stored, 5.0)
    assert [r[0] for r in rows] == [h(n) for n in range(2, 10)]
    assert [r[2] for r in rows] == [10.0 + n for n in range(8)]
    # the same data seen through a later window: still nothing to write, also with awkward decimals
    odd = {h(n): 0.123456 * (n % 7) for n in range(200)}
    stored = {hour: (v, s) for hour, v, s in billing.changed_statistics(odd, {}, 0.0)}
    later = {k: v for k, v in odd.items() if k >= h(50)}
    assert billing.changed_statistics(later, {k: v for k, v in stored.items() if k >= h(50)}, stored[h(49)][1]) == []
