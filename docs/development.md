# How it works

| File (`custom_components/eac_cyprus/`) | Job |
|---|---|
| `api.py` | EAC portal client, XLSX parsing, price download and checks |
| `billing.py` | Billing periods, bill estimate, credit units, chart data and which statistics changed. No Home Assistant imports |
| `coordinator.py` | Decides what to download, writes statistics, builds the sensor data |
| `sensor.py`, `binary_sensor.py` | Entities |
| `config_flow.py` | Setup, password renewal and options |
| `__init__.py` | Setup, the two actions, serves the card |
| `frontend/eac-cyprus-card.js` | Dashboard card, no build step |

## What is downloaded, and when

| When | Days |
|---|---|
| First run | 400 |
| After a restart, and once a week | 150 |
| Other polls | 14, or more if there is a gap to fill |
| `eac_cyprus.import_full_history` | 366 at a time, up to 6 years |

The login token is reused for 12 hours and replaced once if the portal rejects it. Prices are fetched at most every 12 hours. These numbers are in `const.py`.

## Readings

The report has half-hour rows, labelled with the local time at the *end* of the interval. They are added up to UTC hours. When clocks go back, the same local time appears twice, and the second one is read as winter time. A half first hour is dropped, so it cannot replace a full hour.

## Statistics

Four external statistics per supply: `consumption`, `export`, `cost` and `compensation`. Only rows that changed are written. If an old hour changes, the running sum is corrected up to the last stored hour, so it never steps backwards.

The recorder is also the store for old readings: they are read back after a restart, so credit units do not change. Cost rows are not written until real prices have been received.

## Bill

For each two-month period:

```
billable = max(0, imported − exported − credit carried in)
base     = billable × (generation + fuel adjustment)
         + imported × (network + public service obligation)
         + fixed fees
total    = base × (1 + VAT) + billable × RES & EE fund
```

Exports that are left over become credit for the next period. The projected bill scales the kWh to the full period first and then uses the same formula, so credit and fixed fees count once.

## Errors

- **401 at login:** Home Assistant asks for the password.
- **403 at login:** can be a temporary block, so the password is asked for only after at least 3 refusals over at least 5 minutes.
- **Everything else:** the update fails and is tried again at the next poll.

Redirects from the portal are refused, because following one could send the password to another server.

# Tests

```
pip install pytest aiohttp openpyxl==3.1.5 tzdata
pytest -q tests
```

The tests do not need Home Assistant or an EAC account. `tests/test_billing.py` checks the estimate against real bills. GitHub also runs hassfest and the HACS check. On a fork, the HACS check fails until you turn on Issues and add a topic in the repository settings.

To see the card with sample data, open `docs/demo.html` in a browser. Add `?dark=1`, `?lang=el` or `?views=bill,daily` to change it.

When you change a text, update `strings.json`, `translations/en.json` (the same content) and `translations/el.json`. Never commit real readings, supply numbers or addresses.

# Keep the docs up to date

Update the docs in the same change as the code:

| If you change | Update |
|---|---|
| An option, action, sensor, default or requirement | `README.md`, and its Greek section if it is mentioned there |
| A log or error message, or how a problem shows up | `docs/troubleshooting.md` |
| Downloads, statistics, the bill formula, files or tests | `docs/development.md` |
