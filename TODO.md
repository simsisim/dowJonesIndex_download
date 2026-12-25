# TODO

## 0. Verify the midday-close fix (added 2026-12-10)
Rows now carry `Updated` + `Status` (partial / final / confirmed), see README. First real night: Dec 10.
- [ ] Fri 2026-12-11: runs happened (`gh run list -L 8`), Dec 9 `confirmed`, Dec 10 `final`,
      no Dec 9 rows in `data/logs/close_corrections.csv`, Dec 10 identical to StockCharts
      (`python tools/compare_stockcharts.py 2026-12-10`). Full checklist: `../sc_Clone/TODO.md`.
- [ ] Mon 2026-12-14: same for Fri Dec 11 (confirmed only on Monday).
- [ ] After the clock changes (US 2027-03-14, EU 2027-03-28): still final / confirmed.

- [x] 2026-12-25: `final` no longer depends on a fixed 17:30 stamp (Dec 10, 14 and 24 were right but stayed
      `partial`): stamp after the session + fetched after 19:00 New York. Test: `python -m pytest tests`.

## 1. Check that every index gets data from Yahoo Finance
Yahoo doesn't carry every Dow Jones index.
- [x] 2026-10-19: compared `input/DowJonesIndex_list.csv` (103 indexes) with `data/market_data/daily/` (102 files).
      Only **DJUSEH** has no data file.
- [x] 2026-10-19: Yahoo has no data for DJUSEH or DJUSIF under any symbol variant tried
      (`^X`, `X`, `^X.X`, Yahoo search). Decision: keep both in the list as they are.
- [x] 2026-10-27: all 104 files have the same 7 trading days (10-16 .. 10-26), no gaps
- [x] 2026-10-30: all 104 files current through 10-29, no gaps (10 days since 10-16)

## 2. Compare values with the stockCharts project (`../stockCharts`)
stockCharts is the ground truth. Only Close can be compared (its summary has no OHLC/volume).
Run: `python tools/compare_stockcharts.py <YYYY-MM-DD>`

- [x] 2026-10-16 (Fri): 102/103 identical (max diff 0.0000%); DJUSIF has no Yahoo data
- [x] Repeat 2x/week for the next 2 weeks:
  - [x] Tue 2026-10-20 (check Mon 10-19 data): 102/103 identical (max diff 0.0000%)
  - [x] Fri 2026-10-23 (check Thu 10-22 data): 102/103 identical (max diff 0.0000%)
  - [x] Tue 2026-10-27 (check Mon 10-26 data): 102/103 identical (max diff 0.0000%)
  - [x] Fri 2026-10-30 (check Thu 10-29 data): 102/103 identical (max diff 0.0000%)

## 3. Check for missing industries
- [x] 2026-10-19: stockCharts (ground truth) has 103 industries in 11 sectors; ours has 103.
      102 match. Differences: DJUSIF only in stockCharts, DJUSEH only in ours
      (stockCharts dropped it after 2026-07-21). Decision: keep the list as it is.
