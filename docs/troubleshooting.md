# Troubleshooting

Log messages are in *Settings → System → Logs*. Search for `eac_cyprus`.

## Signing in

**"Wrong e-mail or password"**
Sign in at [meterreading-dso.eac.com.cy](https://meterreading-dso.eac.com.cy) with the same details. If that works, wait a few minutes and try again: the portal may be refusing logins for a while.

**"Cannot reach the EAC portal"**
The portal is down, slow or answered with something unexpected. Check that it opens in your browser and try again later.

**"No supply is registered on this account"**
Register your supply on the EAC portal first.

**Home Assistant asks for the password again**
EAC rejected it. Enter the current password. If you changed the *e-mail* of your EAC account, delete the entry and add the integration again.

## Missing or late data

**Today is empty or incomplete.** That is normal: EAC publishes readings a few hours to a day later.

**`Data stale` is on.** No new readings arrived for the number of days set in the options. Check whether the portal itself shows newer readings. If it does, run `eac_cyprus.refresh` and look at the log.

**There is no history before the last 13 months.** Run `eac_cyprus.import_full_history`. It can take several minutes.

**An older reading was corrected by EAC but not here.** Corrections from the last 14 days arrive with the next download, older ones (up to 150 days) within a week. For anything older, run `eac_cyprus.import_full_history`.

**"The EAC report has no interval sheet".** The supply has no smart-meter readings, or EAC changed its report. Download the XLSX from the portal and check that it has a sheet whose name starts with "Interval".

## Wrong amounts

Compare *Last bill (estimated)* with the same bill from EAC and check, in this order:

1. **Dates.** The billing day and odd/even months must match the *first* date on the bill.
2. **Credit units.** With solar, enter a known credit from a recent bill in the options.
3. **Tariff.** Two-rate tariff 02 is not supported.
4. **Fixed fees and VAT.** Compare them with the bill.
5. **Prices.** Past bills are estimated with the current prices, so a changed fuel adjustment makes a difference.

The *projected* bill assumes the rest of the period will be like the part so far. It moves a lot in the first days.

| Log message | Meaning |
|---|---|
| `Known credit starts on … but readings start on …` | The known-credit bill is older than your readings. Import the full history or use a newer bill. |
| `Electricity rates API unavailable` | The price service did not answer. The last known prices are used, or built-in tariff 01 prices if there are none yet. |
| `missing or implausible …` | The price service sent an unusable price. |
| `No live electricity prices yet` | Energy is saved, but costs wait until real prices arrive. The missing costs are then added. |

## Energy dashboard

**The statistics are not in the list.** Wait for the first download to finish, and check that you run Home Assistant 2025.11 or newer.

**Costs are missing.** Look for the price messages above. Energy and cost are separate statistics, so select `…_cost` and `…_compensation` as well.

## Reporting a problem

Open an [issue](https://github.com/nikolas22t/ha-eac-cyprus/issues) with your Home Assistant version, the integration version and the log lines. **Remove your e-mail, address and supply number first**, and never post your password or an EAC report.
