# Elhim Battery Discovery

Discovery run: 2026-06-15. Source inspected with read-only `SELECT` queries.

Important prefix finding: the requested prefix `P0104H01/CMU001/%` has 0 rows in the available IEC104 PostgreSQL database. The matching battery channels are under `P0001H01/CMU001/%` in database `iec104_main2`, `public.archive`.

## D1. Full Channel List

| topic | points | min tmstamp | max tmstamp | min value | max value |
|---|---:|---|---|---:|---:|
| P0001H01/CMU001/AVR | 1 | 2026-05-30 21:30:35.011877 | 2026-05-30 21:30:35.011877 | 1.000 | 1.000 |
| P0001H01/CMU001/Battery_I | 22 | 2026-05-16 23:20:00 | 2026-06-13 09:20:00 | 0.000 | 0.000 |
| P0001H01/CMU001/Battery_Temp | 2633 | 2026-05-16 10:35:00 | 2026-06-15 09:25:00 | 19.075 | 36.533 |
| P0001H01/CMU001/Battery_U | 8592 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | 0.986 | 42.035 |
| P0001H01/CMU001/ChargeableCapacity | 9009 | 2026-05-16 10:31:30.001270 | 2026-06-15 08:59:35.001325 | 1.200 | 120.000 |
| P0001H01/CMU001/ChargePower | 8283 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | -47.476 | 46.964 |
| P0001H01/CMU001/DischargeableCapacity | 9009 | 2026-05-16 10:31:25.001816 | 2026-06-15 08:59:30.001262 | 0.000 | 118.800 |
| P0001H01/CMU001/Ftot | 8592 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | 0.000 | 50.156 |
| P0001H01/CMU001/Ia | 8281 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | 0.000 | 67.224 |
| P0001H01/CMU001/Ib | 8283 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | 0.000 | 67.278 |
| P0001H01/CMU001/Ic | 8282 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | 0.000 | 69.500 |
| P0001H01/CMU001/MaxCapacity | 1 | 2026-05-30 21:30:35.006138 | 2026-05-30 21:30:35.006138 | 95.000 | 95.000 |
| P0001H01/CMU001/MinCapacity | 1 | 2026-06-10 12:41:00.008681 | 2026-06-10 12:41:00.008681 | 30.000 | 30.000 |
| P0001H01/CMU001/Online | 35 | 2026-05-16 23:16:10.509977 | 2026-06-13 09:15:27.065908 | 0.000 | 1.000 |
| P0001H01/CMU001/PCSOnOff | 10897 | 2026-05-16 10:04:00.000879 | 2026-06-15 10:12:00.000822 | 0.000 | 1.000 |
| P0001H01/CMU001/PFtot | 22 | 2026-05-16 23:20:00 | 2026-06-13 09:20:00 | 0.000 | 0.000 |
| P0001H01/CMU001/Ptot | 8283 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | -47.476 | 46.964 |
| P0001H01/CMU001/Qtot | 8283 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | -1.404 | 0.659 |
| P0001H01/CMU001/RatedCapacity | 1 | 2026-06-06 22:31:25.004619 | 2026-06-06 22:31:25.004619 | 120.000 | 120.000 |
| P0001H01/CMU001/RatedPower | 1 | 2026-05-30 21:30:39.282532 | 2026-05-30 21:30:39.282532 | 50.000 | 50.000 |
| P0001H01/CMU001/SetPointAbs | 11241 | 2026-05-16 10:30:20.000413 | 2026-06-15 09:00:31.944677 | -4800.000 | 4800.000 |
| P0001H01/CMU001/SOH | 3 | 2026-05-16 23:16:17.270290 | 2026-06-03 10:52:22.389995 | 0.000 | 100.000 |
| P0001H01/CMU001/SPI2 | 3350 | 2026-05-16 10:30:25.642156 | 2026-06-15 09:00:32.747069 | 0.000 | 1.000 |
| P0001H01/CMU001/SPI3 | 3350 | 2026-05-16 10:30:25.642445 | 2026-06-15 09:00:32.747211 | 0.000 | 1.000 |
| P0001H01/CMU001/StorageSOC | 9015 | 2026-05-16 10:31:23.959160 | 2026-06-15 08:59:27.024700 | 0.000 | 99.000 |
| P0001H01/CMU001/Ua | 8592 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | 0.000 | 243.165 |
| P0001H01/CMU001/Ub | 8592 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | 0.000 | 243.056 |
| P0001H01/CMU001/Uc | 8592 | 2026-05-16 10:05:00 | 2026-06-15 10:10:00 | 0.000 | 242.196 |

## D2. SoC

Direct SoC channel found: `P0001H01/CMU001/StorageSOC`. Range: 0..99, normal operating range on checked days is about 29..99.

## D3. Energy Counter Units

No `EnergyCharged*` or `EnergyDischarged*` topics exist under the discovered prefix. Searches for `%EnergyCharged%` returned 0 rows in `iec104_main2.public.archive`. Therefore Wh/kWh counter-unit discovery cannot be performed on this dataset.

Fallback energy source: `P0001H01/CMU001/Ptot` / `ChargePower`, interpreted as kW. On full days, 5-minute integration produces plausible turnover for the discovered battery metadata (`RatedCapacity=120`, `RatedPower=50`): for 2026-06-09, charge 192.013 kWh and discharge 192.359 kWh.

Counter multiplier to kWh: not applicable because counters are absent. Power integration multiplier is `sample_kw * sample_minutes / 60`.

## D4. Counter Choice For 15-Min Differences

No Total/Today energy counters are available, so counter differencing is not possible. Reader uses instantaneous power fallback:

- topic: `Ptot` first, `ChargePower` if `Ptot` is absent
- `value > 0` = charge
- `value < 0` = discharge
- 15-minute slot energy integrates positive and negative parts separately

Sign check: SoC generally rises during positive `Ptot` periods and falls during negative `Ptot` periods.

## D5. tmstamp Time Zone

`tmstamp` is stored without timezone but behaves as UTC in the available database. Evidence: latest archive point during discovery was `2026-06-15 10:12:00`, while the machine time was `2026-06-15T10:12:33+00:00` / `2026-06-15T13:12:33+03:00` Europe/Sofia. If `tmstamp` were Sofia local time, the archive would appear about three hours stale; it is instead current in UTC.

Reader therefore treats naive `tmstamp` as UTC and returns `slot_start_utc` with `timezone.utc`.

## D6. Quality And Write Step

Quality distribution under `P0001H01/CMU001/%`:

| quality | points | min tmstamp | max tmstamp |
|---:|---:|---|---|
| 0 | 151211 | 2026-05-16 10:04:00.000879 | 2026-06-15 10:12:00.000822 |
| NULL | 35 | 2026-05-16 23:16:10.509977 | 2026-06-13 09:15:27.065908 |

Valid data filter: `quality = 0`.

Archive cadence:

- `Ptot` / `ChargePower`: mostly periodic 300-second samples.
- `StorageSOC`, `ChargeableCapacity`, `DischargeableCapacity`: change/event-like, commonly 60..105 seconds between changes.

## Verified 15-Min Day

Day: 2026-06-09 UTC. Reader output: 96 slots, 96 `quality_ok`. Totals: charge 192.013 kWh, discharge 192.359 kWh. Direct SQL 5-minute integration of `Ptot` for the same day gives the same totals.

| slot UTC | charge_kwh | discharge_kwh | soc_pct | quality_ok |
|---|---:|---:|---:|---|
| 00:00 | 0.000 | 7.391 | 51 | yes |
| 00:15 | 0.000 | 8.397 | 41 | yes |
| 00:30 | 0.000 | 1.191 |  | yes |
| 00:45 | 7.501 | 0.023 | 51 | yes |
| 01:00 | 9.649 | 0.000 | 61 | yes |
| 01:15 | 10.299 | 0.000 | 71 | yes |
| 01:30 | 10.659 | 0.000 | 80 | yes |
| 01:45 | 7.870 | 0.000 | 85 | yes |
| 02:00 | 1.121 | 0.045 |  | yes |
| 02:15 | 0.000 | 7.581 | 75 | yes |
| 02:30 | 0.000 | 8.272 | 65 | yes |
| 02:45 | 0.000 | 1.542 |  | yes |
| 03:00 | 7.412 | 0.023 | 75 | yes |
| 03:15 | 10.456 | 0.000 | 85 | yes |
| 03:30 | 2.574 | 0.046 |  | yes |
| 03:45 | 0.000 | 0.070 |  | yes |
| 04:00 | 0.000 | 0.068 |  | yes |
| 04:15 | 0.000 | 7.502 | 75 | yes |
| 04:30 | 0.000 | 8.522 | 65 | yes |
| 04:45 | 0.000 | 4.979 | 60 | yes |
| 05:00 | 0.000 | 8.119 | 50 | yes |
| 05:15 | 0.000 | 10.075 | 40 | yes |
| 05:30 | 0.000 | 10.429 | 31 | yes |
| 05:45 | 0.000 | 1.886 |  | yes |
| 06:00 | 0.000 | 0.067 |  | yes |
| 06:15 | 0.000 | 0.068 |  | yes |
| 06:30 | 0.000 | 0.067 |  | yes |
| 06:45 | 7.480 | 0.023 | 41 | yes |
| 07:00 | 9.575 | 0.000 | 51 | yes |
| 07:15 | 10.071 | 0.000 | 61 | yes |
| 07:30 | 10.314 | 0.000 | 71 | yes |
| 07:45 | 10.956 | 0.000 | 80 | yes |
| 08:00 | 11.533 | 0.000 | 89 | yes |
| 08:15 | 4.098 | 0.023 |  | yes |
| 08:30 | 0.000 | 7.547 | 79 | yes |
| 08:45 | 0.000 | 9.057 | 69 | yes |
| 09:00 | 0.000 | 8.505 | 59 | yes |
| 09:15 | 0.000 | 8.788 | 49 | yes |
| 09:30 | 0.000 | 0.636 |  | yes |
| 09:45 | 0.000 | 6.168 | 40 | yes |
| 10:00 | 0.000 | 1.389 |  | yes |
| 10:15 | 7.495 | 0.023 | 50 | yes |
| 10:30 | 9.935 | 0.000 | 61 | yes |
| 10:45 | 10.663 | 0.000 | 72 | yes |
| 11:00 | 4.131 | 0.029 |  | yes |
| 11:15 | 0.000 | 0.070 |  | yes |
| 11:30 | 6.946 | 0.023 | 81 | yes |
| 11:45 | 3.036 | 0.079 |  | yes |
| 12:00 | 6.534 | 0.023 | 91 | yes |
| 12:15 | 3.443 | 0.018 | 92 | yes |
| 12:30 | 0.000 | 0.069 |  | yes |
| 12:45 | 0.000 | 0.070 |  | yes |
| 13:00 | 1.119 | 0.023 | 94 | yes |
| 13:15 | 0.000 | 0.093 |  | yes |
| 13:30 | 0.000 | 0.156 |  | yes |
| 13:45 | 0.000 | 0.069 |  | yes |
| 14:00 | 0.000 | 0.068 |  | yes |
| 14:15 | 0.000 | 0.069 |  | yes |
| 14:30 | 0.000 | 0.069 |  | yes |
| 14:45 | 0.000 | 0.070 |  | yes |
| 15:00 | 0.000 | 0.070 |  | yes |
| 15:15 | 0.000 | 0.071 |  | yes |
| 15:30 | 0.000 | 0.069 |  | yes |
| 15:45 | 0.000 | 0.070 |  | yes |
| 16:00 | 0.000 | 0.068 |  | yes |
| 16:15 | 0.000 | 0.070 |  | yes |
| 16:30 | 0.000 | 0.068 |  | yes |
| 16:45 | 0.000 | 0.069 |  | yes |
| 17:00 | 0.000 | 0.068 |  | yes |
| 17:15 | 0.000 | 0.068 | 92 | yes |
| 17:30 | 0.000 | 7.148 | 82 | yes |
| 17:45 | 0.000 | 9.142 | 72 | yes |
| 18:00 | 0.000 | 2.483 |  | yes |
| 18:15 | 0.000 | 0.068 |  | yes |
| 18:30 | 0.000 | 7.152 | 62 | yes |
| 18:45 | 0.000 | 11.145 | 52 | yes |
| 19:00 | 0.000 | 9.846 | 42 | yes |
| 19:15 | 0.000 | 10.839 | 32 | yes |
| 19:30 | 0.000 | 3.197 |  | yes |
| 19:45 | 0.000 | 0.070 |  | yes |
| 20:00 | 0.000 | 0.070 |  | yes |
| 20:15 | 0.000 | 0.069 |  | yes |
| 20:30 | 0.000 | 0.070 |  | yes |
| 20:45 | 0.000 | 0.070 |  | yes |
| 21:00 | 0.000 | 0.069 |  | yes |
| 21:15 | 0.000 | 0.070 |  | yes |
| 21:30 | 0.000 | 0.069 |  | yes |
| 21:45 | 0.000 | 0.069 |  | yes |
| 22:00 | 0.000 | 0.069 |  | yes |
| 22:15 | 0.000 | 0.068 |  | yes |
| 22:30 | 0.000 | 0.069 |  | yes |
| 22:45 | 0.000 | 0.068 |  | yes |
| 23:00 | 0.000 | 0.068 | 31 | yes |
| 23:15 | 0.000 | 0.068 |  | yes |
| 23:30 | 0.000 | 0.068 |  | yes |
| 23:45 | 7.140 | 0.023 | 41 | yes |
