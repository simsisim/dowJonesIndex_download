"""
Download and incrementally append OHLCV data for DJ sector indexes from Yahoo Finance.
Mirrors the pattern used in downloadData_v1/src/get_marketData.py.
"""

import os
import time
import logging
from datetime import datetime, timedelta

import pandas as pd
import yfinance as yf

from src.config import PARAMS_DIR

log = logging.getLogger(__name__)

NY = "America/New_York"
FETCH_FINAL_AFTER = pd.Timedelta(hours=19)   # Yahoo's DJ close batch is done by then (latest seen 18:41 NY)
STATUS_RANK = {"unknown": 0, "partial": 1, "final": 2, "confirmed": 3}
CALENDAR_FILE = os.path.join("data", "market_data", "daily", "GSPC.csv")   # trading days


def _fmt_time(t) -> str:
    return "" if t is None or pd.isna(t) else t.strftime("%Y-%m-%d %H:%M:%S %Z")


def _session_close(day) -> pd.Timestamp:
    """End of the US session of a trading day: 16:00 New York, 13:00 on the
    short days (July 3, the day after Thanksgiving, December 24)."""
    day = pd.Timestamp(day.date())
    after_thanksgiving = day.month == 11 and day.weekday() == 4 and 23 <= day.day <= 29
    short = (day.month, day.day) in ((7, 3), (12, 24)) or after_thanksgiving
    return (day + pd.Timedelta(hours=13 if short else 16)).tz_localize(NY)


def _is_final(day, updated, fetched) -> bool:
    """Is Yahoo's bar of `day` the closing one? Yes when Yahoo last updated it
    after the session AND we fetched it after Yahoo's evening batch. The time of
    the update alone doesn't tell: the batch came at 17:06 (short day), 17:27 and
    17:37, and some indexes keep a 16:00 or 16:35 stamp on their final close."""
    if pd.isna(updated):
        return False
    batch_done = (pd.Timestamp(day.date()) + FETCH_FINAL_AFTER).tz_localize(NY)
    return updated >= _session_close(day) and fetched >= batch_done


def _yahoo_time(v):
    """Yahoo's regularMarketTime in New York time (yfinance gives seconds or a Timestamp)."""
    if v is None:
        return pd.NaT
    t = pd.to_datetime(v, unit="s", utc=True) if isinstance(v, (int, float)) else pd.Timestamp(v)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    return t.tz_convert(NY)


def _previous_close(meta: dict):
    """Yahoo's close of the day before its latest bar.

    yfinance 1.5 passes it on as previousClose; 1.8 dropped that field, so
    otherwise price − the day's change (both from Yahoo, same value). Not
    chartPreviousClose: yfinance asks for a wider range, so that one can be
    days older (^GSPC on 2026-12-10 with 1.5.2), and not fast_info (computed
    by yfinance from hourly bars, a few cents off).
    """
    if meta.get("previousClose") is not None:
        return float(meta["previousClose"])
    price, chg = meta.get("regularMarketPrice"), meta.get("fulldayChange")
    if price is None or chg is None:
        return None
    return round(float(price) - float(chg), 6)


_CALENDAR: list | None = None


def _trading_day_before(day: pd.Timestamp):
    """The trading day before `day` (S&P 500 days in the same download), or None."""
    global _CALENDAR
    if _CALENDAR is None:
        try:
            idx = pd.read_csv(CALENDAR_FILE, usecols=["Date"])["Date"]
            _CALENDAR = sorted(_to_date_index(pd.Index(idx)))
        except Exception:
            _CALENDAR = []
    earlier = [d for d in _CALENDAR[-30:] if d < day]
    if not earlier:
        return None
    # the S&P file may not have reached `day` yet: then every weekday between
    # its last day and `day` must be absent (else a day would be skipped)
    last = earlier[-1]
    if _CALENDAR[-1] < day and len(pd.bdate_range(last + pd.Timedelta(days=1),
                                                  day - pd.Timedelta(days=1))):
        return None
    return last


def _to_date_index(index: pd.Index) -> pd.DatetimeIndex:
    """Return a tz-naive DatetimeIndex (date only, no time component).

    Handles three cases yfinance/pandas can produce:
      - DatetimeTZDtype index  (yfinance >= 1.x)
      - object index of tz-aware strings  (old CSVs saved before this fix)
      - already tz-naive DatetimeIndex
    """
    idx = pd.to_datetime(index, utc=True)   # parse everything as UTC-aware
    return idx.tz_convert(None).normalize() # strip tz, keep date at midnight


class IndexDataRetriever:
    """
    Downloads OHLCV data for a list of index tickers from Yahoo Finance.
    Supports incremental updates: only new rows are fetched after first download.
    """

    def __init__(self, config: dict):
        """
        Args:
            config: dict with keys:
                interval    - '1d', '1wk', or '1mo'
                folder      - output directory for CSV files
                tickers_df  - DataFrame with columns [symbol, yf_symbol, sector, name]
                start_date  - start date string for first-time download (e.g. '1990-01-01')
        """
        self.config = config
        self.interval = config["interval"]
        self.folder = config["folder"]
        self.tickers_df = config["tickers_df"]
        self.start_date = config.get("start_date", "1990-01-01")
        self.failed: list[dict] = []
        self.successful: list[str] = []
        self.corrections: list[dict] = []

    # ── core helpers ──────────────────────────────────────────────────────────

    def _file_path(self, yf_symbol: str) -> str:
        safe = yf_symbol.replace("^", "")   # e.g. ^DJUSAV → DJUSAV.csv
        return os.path.join(self.folder, f"{safe}.csv")

    def _latest_file_date(self, file_path: str):
        """Return most recent date stored in an existing CSV, or None."""
        if not os.path.isfile(file_path):
            return None
        try:
            df = pd.read_csv(file_path, index_col="Date", parse_dates=True)
            if df.empty:
                return None
            idx = df.index.max()
            return idx.date() if hasattr(idx, "date") else pd.to_datetime(str(idx)).date()
        except Exception as e:
            log.warning(f"Could not read {file_path}: {e}")
            return None

    def _latest_yf_date(self, yf_symbol: str):
        """Fetch the most recent available date from Yahoo Finance."""
        try:
            row = yf.Ticker(yf_symbol).history(period="1d")
            if row.empty:
                return None
            idx = row.index[0]
            return idx.date() if hasattr(idx, "date") else pd.to_datetime(str(idx)).date()
        except Exception as e:
            log.warning(f"Could not fetch latest date for {yf_symbol}: {e}")
            return None

    # ── download one ticker ───────────────────────────────────────────────────

    def _update_one(self, yf_symbol: str, sc_symbol: str, name: str, sector: str):
        file_path = self._file_path(yf_symbol)
        latest_yf = self._latest_yf_date(yf_symbol)

        if latest_yf is None:
            self.failed.append({"sc_symbol": sc_symbol, "yf_symbol": yf_symbol,
                                 "sector": sector, "name": name, "error": "no data on YF"})
            return

        latest_file = self._latest_file_date(file_path)

        if latest_file is not None and latest_file > latest_yf:
            self.successful.append(yf_symbol)
            return

        # Re-fetch latest_file itself so a partial bar saved during market hours
        # gets overwritten by the final close (merge keeps the last duplicate).
        start_date = self.start_date if latest_file is None else \
                     latest_file.strftime("%Y-%m-%d")
        # yfinance's `end` is exclusive and DJ indexes only expose the latest bar,
        # so end must be after latest_yf or a run before midnight UTC loses that day.
        end_date = (max(latest_yf, datetime.now().date()) + timedelta(days=1)).strftime("%Y-%m-%d")

        try:
            ticker_obj = yf.Ticker(yf_symbol)
            new_data = ticker_obj.history(start=start_date, end=end_date,
                                          interval=self.interval)
        except Exception as e:
            self.failed.append({"sc_symbol": sc_symbol, "yf_symbol": yf_symbol,
                                 "sector": sector, "name": name, "error": str(e)})
            return

        # Flatten MultiIndex columns (yfinance sometimes returns these)
        if isinstance(new_data.columns, pd.MultiIndex):
            new_data.columns = new_data.columns.get_level_values(0)

        # Normalize index to tz-naive dates — yfinance >=1.x returns
        # DatetimeTZDtype; old CSVs may have been saved with offset strings
        # (e.g. "2026-06-09 00:00:00-04:00").  A mixed index crashes sort_index.
        new_data.index = _to_date_index(new_data.index)
        new_data.index.name = "Date"

        # Keep only OHLCV
        ohlcv = [c for c in ["Open", "High", "Low", "Close", "Volume"] if c in new_data.columns]
        new_data = new_data[ohlcv]

        if new_data.empty:
            self.successful.append(yf_symbol)
            return

        existing = None
        if os.path.isfile(file_path):
            existing = pd.read_csv(file_path, index_col="Date")
            existing.index = _to_date_index(existing.index)

        if self.interval == "1d":
            merged = self._merge_daily(existing, new_data, ticker_obj.history_metadata,
                                       yf_symbol)
        elif existing is not None:
            existing = existing[[c for c in ohlcv if c in existing.columns]]
            merged = pd.concat([existing, new_data])
            merged = merged[~merged.index.duplicated(keep="last")]
            merged.sort_index(inplace=True)
        else:
            merged = new_data

        merged.to_csv(file_path)
        self.successful.append(yf_symbol)

    # ── daily rows: what each value is ───────────────────────────────────────
    #
    # Yahoo keeps no history for the DJ indexes: only the latest bar, and that
    # bar can be a midday value. Each daily row therefore says what it is:
    #   Updated  Yahoo's own time of its last update of the value (New York)
    #   Status   partial   may still change
    #            final     updated after the session and fetched after Yahoo's
    #                      evening batch (see _is_final)
    #            confirmed equal to Yahoo's previous close, given with the next
    #                      day's bar: the official close (see _previous_close)
    #            unknown   saved before this column existed
    # A row is never replaced by one with a weaker status.

    def _merge_daily(self, existing, new_data, meta, yf_symbol):
        new_data = new_data.copy()
        upd = _yahoo_time((meta or {}).get("regularMarketTime"))
        new_data["Updated"] = ""
        new_data["Status"] = "final"            # bars before the latest are past days
        last = new_data.index[-1]
        new_data.loc[last, "Updated"] = _fmt_time(upd)
        new_data.loc[last, "Status"] = "final" if _is_final(last, upd, pd.Timestamp.now(tz=NY)) else "partial"
        # Yahoo's previousClose belongs to the day before the bar its update
        # time is on; only use it when that bar is the latest one we got
        same_bar = pd.notna(upd) and upd.date() == last.date()

        if existing is None:
            return new_data
        for col, default in (("Updated", ""), ("Status", "unknown")):
            if col not in existing:
                existing[col] = default
        existing = existing[list(new_data.columns)]
        if same_bar:
            existing = self._confirm_previous(existing, last, meta, yf_symbol)

        rank = lambda s: s.map(STATUS_RANK).fillna(0)
        both = new_data.index.intersection(existing.index)
        weaker = both[(rank(new_data.loc[both, "Status"]) < rank(existing.loc[both, "Status"])).to_numpy()]
        new_data = new_data.drop(weaker)
        merged = pd.concat([existing, new_data])
        merged = merged[~merged.index.duplicated(keep="last")]
        return merged.sort_index()

    def _confirm_previous(self, existing, last_bar, meta, yf_symbol):
        """Set the trading day before `last_bar` to Yahoo's previous close."""
        prev = _previous_close(meta or {})
        day = _trading_day_before(last_bar)
        if prev is None or day is None:
            return existing
        old = existing["Close"].get(day)
        if day in existing.index and existing.at[day, "Status"] == "confirmed" \
                and abs(old / prev - 1) < 1e-6:
            return existing
        if old is None or pd.isna(old) or abs(old / prev - 1) > 1e-6:
            self.corrections.append({"run": _fmt_time(pd.Timestamp.now(tz=NY)),
                                     "symbol": yf_symbol, "date": day.strftime("%Y-%m-%d"),
                                     "status_was": existing["Status"].get(day, "missing"),
                                     "close_was": old, "close_now": prev})
        if day not in existing.index:
            existing.loc[day] = pd.Series(dtype=object)
            existing = existing.sort_index()
        existing.at[day, "Close"] = prev
        existing.at[day, "Status"] = "confirmed"
        return existing

    # ── public entry point ────────────────────────────────────────────────────

    def update_all(self):
        total = len(self.tickers_df)

        for i, (_, row) in enumerate(self.tickers_df.iterrows(), 1):
            self._update_one(
                yf_symbol=row["yf_symbol"],
                sc_symbol=row["symbol"],
                name=row.get("name", ""),
                sector=row.get("sector", ""),
            )
            time.sleep(0.2)
            if i % 50 == 0:
                time.sleep(10)

        self._save_failed()
        self._save_corrections()
        print(f"  {self.interval}: {len(self.successful)}/{total} OK"
              + (f"  —  {len(self.failed)} FAILED (see logs/failed_tickers.csv)" if self.failed else ""))

    def _save_corrections(self):
        """Append the closes that Yahoo's previous close changed (or added)."""
        if not self.corrections:
            return
        path = os.path.join(PARAMS_DIR["LOGS_DIR"], "close_corrections.csv")
        df = pd.DataFrame(self.corrections)
        df.to_csv(path, mode="a", index=False, header=not os.path.isfile(path))
        print(f"  {len(df)} closes set from Yahoo's previous close (see {path})")

    def _save_failed(self):
        failed_path = os.path.join(PARAMS_DIR["LOGS_DIR"], "failed_tickers.csv")
        if self.failed:
            pd.DataFrame(self.failed).to_csv(failed_path, index=False)
            log.warning(f"{len(self.failed)} failed tickers saved to {failed_path}")
        elif os.path.isfile(failed_path):
            os.remove(failed_path)


def run_index_data_retrieval(config: dict):
    retriever = IndexDataRetriever(config)
    retriever.update_all()
