"""Constants for the EAC Cyprus integration."""

from datetime import timedelta

DOMAIN = "eac_cyprus"

PORTAL = "https://meterreading-dso.eac.com.cy/api/portal"
RATES_URL = "https://electricity-calculator.cy/api/getCurrentRate"
TZ_NAME = "Europe/Nicosia"

CONF_SERVICE_POINT = "service_point"
CONF_BILLING_DAY = "billing_day"
CONF_BILLING_MONTHS = "billing_months"  # "odd" or "even": months in which a billing period starts
CONF_TARIFF = "tariff"
CONF_FIXED_FEES = "fixed_fees"
CONF_VAT = "vat_percent"
CONF_SCAN_HOURS = "scan_hours"
CONF_STALE_DAYS = "stale_days"
CONF_CREDIT_DATE = "credit_anchor_date"  # start date of a bill whose carried-in credit is known
CONF_CREDIT_KWH = "credit_anchor_kwh"

DEFAULT_SCAN_HOURS = 6
DEFAULT_STALE_DAYS = 4
DAILY_DAYS = 62
MONTHS_KEPT = 25
PROFILE_DAYS = 30
FULL_HISTORY_YEARS = 6
CARD_URL = "/eac_cyprus/eac-cyprus-card.js"

DEFAULT_BILLING_DAY = 24
DEFAULT_BILLING_MONTHS = "odd"
DEFAULT_TARIFF = "01"
# Meter data management (0.94) + electricity supply (8.00) per bimonthly bill, excl. VAT
DEFAULT_FIXED_FEES = 8.94

DEFAULT_VAT = 5.0  # percent
HISTORY_DAYS = 400  # downloaded on the first run
REFRESH_DAYS = 150  # downloaded after a restart and once a week, to pick up late corrections
RECENT_DAYS = 14  # downloaded on every other run
REFRESH_INTERVAL = timedelta(days=7)
RATES_INTERVAL = timedelta(hours=12)  # prices change about once a month
TOKEN_REUSE = timedelta(hours=12)  # the portal's tokens last 24 hours

# Fallback prices (tariff 01, €/kWh excl. VAT) if the rates API is unreachable
FALLBACK_RATES = {
    "electricityGeneration": 0.1789,
    "networkUsage": 0.0393,
    "fuelAdjustment": 0.08,
    "publicServiceObligation": 0.00051,
    "resEsFund": 0.005,
}
