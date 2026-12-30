# EAC Cyprus for Home Assistant

Brings your **Electricity Authority of Cyprus (EAC / ΑΗΚ) smart-meter data** into Home Assistant and estimates your **next bill**, including **net metering** (συμψηφισμός μετρήσεων) for homes with solar.

It signs in to the official EAC meter-reading portal ([meterreading-dso.eac.com.cy](https://meterreading-dso.eac.com.cy)) with your own account, the same way you would in the browser.

> Unofficial. Not affiliated with or endorsed by the Electricity Authority of Cyprus.

## What you get

**Energy dashboard history** (hourly, imported with the real timestamps):

| Statistic | Use it in *Settings → Dashboards → Energy → Electricity grid* as |
|---|---|
| `eac_cyprus:<supply>_consumption` | Grid consumption |
| `eac_cyprus:<supply>_export` | Return to grid |
| `eac_cyprus:<supply>_cost` | "Use an entity tracking the total costs" (consumption) |
| `eac_cyprus:<supply>_compensation` | "Use an entity tracking the total compensation" (return) |

On the first run it downloads about 13 months of history.

**Sensors** for the current billing period:

- Bill so far / Bill projected (€)
- Imported, exported and billable kWh this period
- Credit units carried in from the previous bill
- Last day imported / exported
- Import price and export credit (€/kWh, VAT included)
- Last bill (estimated)

The **Overview** sensor holds the bill so far and the data for the dashboard card. Diagnostics: `Data available until`, `Data lag`, `Last update` and a `Data stale` problem sensor.

The bill estimate reproduces the EAC bill lines: electricity generation, fuel adjustment, network use, public service obligation, fixed fees, VAT (5 % unless you change it) and the RES & EE fund. Prices come from the [Cyprus electricity cost API](https://electricity-calculator.cy/api/) and follow the monthly fuel adjustment.


## Dashboard card (built in)

<img src="docs/screenshots/full.png" width="420" alt="EAC Cyprus card">

<p>
<img src="docs/screenshots/charts.png" width="100%">
<img src="docs/screenshots/profile-bills.png" width="100%">
</p>

| Bill | Breakdown | Dark theme, Greek |
|---|---|---|
| ![bill](docs/screenshots/bill.png) | ![breakdown](docs/screenshots/breakdown.png) | <img src="docs/screenshots/full-dark-el.png" width="260"> |

*Screenshots use synthetic sample data (`docs/demo.html`), not a real household.*

The integration serves its own Lovelace card — no HACS frontend install needed:

```yaml
type: custom:eac-cyprus-card
entity: sensor.eac_<supply>_overview   # optional, first EAC supply is used
view: full    # full | bill | breakdown | daily | monthly | profile | periods
days: 30      # daily chart
months: 13    # monthly chart
language: el  # optional, follows HA language (en/el)
```

Shows bill so far vs projected with period progress, imported/exported/billable kWh and credit units, a bill breakdown (energy, fuel adjustment, network, PSO, fees, VAT, RES), daily and monthly import/export bars, an average-day hourly profile and the estimated history of past bills.

## Actions

| Action | What it does |
|---|---|
| `eac_cyprus.refresh` | Download the latest readings now. |
| `eac_cyprus.import_full_history` | Download everything the portal has (up to 6 years) and correct the statistics. Run it once if you want more than the first 13 months. |

Only administrators and automations can run them. Both work on every supply you have added.

## Options

*Settings → Devices & services → EAC Cyprus → Configure*

| Option | Default | Notes |
|---|---|---|
| Billing period start day | 24 | 1–28, the **first** date on your bill |
| Periods start in | Odd months | Odd or even months |
| Tariff | 01 | 01 domestic, 08 vulnerable groups. 02 (two-rate) is not supported yet |
| Fixed fees per bill | €8.94 | Excluding VAT: meter data management + electricity supply |
| VAT | 5 % | Change it if the rate on your bill changes |
| Polling interval | 6 hours | 1–24 hours |
| Data-stale threshold | 4 days | When `Data stale` turns on |
| Known credit: bill start date | – | Optional, see below |
| Known credit: kWh carried into that bill | 0 | Optional, see below |

**Known credit units.** Without this, credit is assumed to be 0 at the oldest billing period with readings. If you have solar, take a recent bill and enter its first date and the kWh carried into it. Credit is then counted from that bill. Choose a bill that is not older than your readings.

## Example: tell me when the data is late

Replace `<supply>` with your supply number. Entity names can differ, so check them in *Settings → Devices & services → Entities*.

```yaml
alias: EAC data is late
triggers:
  - trigger: state
    entity_id: binary_sensor.eac_<supply>_data_stale
    to: "on"
actions:
  - action: persistent_notification.create
    data:
      title: EAC Cyprus
      message: No new smart-meter readings from EAC for several days.
```

## Requirements

- Home Assistant 2025.11 or newer.
- An EAC smart meter.
- An account on [meterreading-dso.eac.com.cy](https://meterreading-dso.eac.com.cy) with your supply registered (if you can download the "readings & consumption" XLSX there, this integration will work).

## Installation

### HACS (recommended)

1. HACS → ⋮ → **Custom repositories** → add `https://github.com/nikolas22t/ha-eac-cyprus`, category **Integration**.
2. Search for **EAC Cyprus**, install, restart Home Assistant.

### Manual

Copy `custom_components/eac_cyprus` into your `config/custom_components/` folder and restart.

## Setup

*Settings → Devices & services → Add integration → EAC Cyprus*

1. Enter the e-mail and password of your EAC portal account.
2. If the account has several supplies, pick one (add the integration again for each extra supply).
3. Enter the billing cycle from your last bill, using the **first** date of the period:
   - "24/07/2026 – 24/09/2026" → day **24**, **odd** months (July)
   - "03/08/2026 – 02/10/2026" → day **3**, **even** months (August), not 2

You can change the billing settings later under *Configure*.

After a day or two, compare *Last bill (estimated)* with your real bill. If it is far off, see [Troubleshooting](docs/troubleshooting.md).

### Removing it

Delete the entry in *Settings → Devices & services → EAC Cyprus*, then remove the integration from HACS (or delete its folder) and restart. The imported energy statistics stay in Home Assistant's database.

## Good to know

- **Data is late.** EAC publishes the readings a few hours to a day later, so today is empty or incomplete. The integration checks every 6 hours. A normal download covers 14 days; once a week and after a restart it covers 150 days, to pick up late corrections.
- **Bill dates:** EAC reads the meter a day or two earlier or later from bill to bill, while the integration uses the same day every time. An estimated bill can therefore differ by a few kWh.
- **Net metering:** each exported kWh offsets an imported kWh, but the network charge and PSO are still paid on every imported kWh. Extra exports become credit units for the next bill. Credit is counted from the oldest complete billing period the integration has readings for (about 13 months back on the first run), assuming no credit before that. Readings are kept in Home Assistant's statistics, so this does not change after a restart.
- **Cost history is an estimate.** Every download writes its hours with the current prices, not the prices of that time. The estimated past bills also use the current prices.
- If the price API is down, the last known prices are used. Cost history is not written until real prices have been received once.
- The projected bill scales the imported and exported kWh so far to the full period, then applies the carried-in credit and fixed fees once.
- **Two-rate tariff (02) is not supported yet:** one energy price is used for every hour, so its figures will be wrong.

## Privacy and security

- Your e-mail and password are sent only to the EAC portal, over HTTPS. The price API receives only the tariff code.
- The password is stored **unencrypted** in Home Assistant's configuration, like other integrations that log in to a cloud service. Use a password you do not use elsewhere, and encrypt your backups.
- Your supply number is part of the entity and statistic names, and your address is shown as the device model. Hide both before you share screenshots or logs.

## Help and development

- [Troubleshooting](docs/troubleshooting.md)
- [How it works and how to run the tests](docs/development.md)

## Ελληνικά

Η ενσωμάτωση συνδέεται με τον λογαριασμό σας στην πύλη μετρήσεων της ΑΗΚ, φέρνει την ωριαία κατανάλωση και εξαγωγή του έξυπνου μετρητή στο Energy dashboard του Home Assistant και υπολογίζει τον επόμενο λογαριασμό, μαζί με τον συμψηφισμό μετρήσεων για φωτοβολταϊκά. Τα δεδομένα έρχονται με καθυστέρηση από λίγες ώρες έως μία μέρα, όπως και στην πύλη της ΑΗΚ.

**Τι χρειάζεστε:** Home Assistant 2025.11 ή νεότερο, έξυπνο μετρητή και λογαριασμό στην [πύλη της ΑΗΚ](https://meterreading-dso.eac.com.cy).

**Εγκατάσταση**

1. HACS → ⋮ → **Custom repositories** → προσθέστε `https://github.com/nikolas22t/ha-eac-cyprus` με κατηγορία **Integration**.
2. Εγκαταστήστε το **EAC Cyprus** και κάντε επανεκκίνηση του Home Assistant.
3. *Ρυθμίσεις → Συσκευές & υπηρεσίες → Προσθήκη ενσωμάτωσης → EAC Cyprus* και συνδεθείτε με το e-mail και τον κωδικό της πύλης.
4. Δώστε την **πρώτη** ημερομηνία της περιόδου από τον τελευταίο λογαριασμό. Για «24/07/2026 – 24/09/2026» βάλτε ημέρα **24** και **μονούς** μήνες.

**Καλό είναι να ξέρετε**

- Αν έχετε φωτοβολταϊκά, δηλώστε στις ρυθμίσεις τις πιστωτικές μονάδες ενός πρόσφατου λογαριασμού, για σωστό υπολογισμό.
- Η διατίμηση 02 (διπλής χρέωσης) δεν υποστηρίζεται ακόμη: τα ποσά θα είναι λάθος.
- Το ιστορικό κόστους υπολογίζεται με τις τρέχουσες τιμές, άρα είναι εκτίμηση.
- Ο κωδικός αποθηκεύεται χωρίς κρυπτογράφηση στο Home Assistant. Χρησιμοποιήστε κωδικό που δεν έχετε αλλού.

## License

MIT
