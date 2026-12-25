"""When is a Yahoo bar the closing one? Cases seen in December 2026."""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import market_data as md  # noqa: E402


def ny(s):
    return pd.Timestamp(s, tz=md.NY)


@pytest.mark.parametrize('updated, fetched, final', [
    ('2026-12-10 17:27', '2026-12-10 23:00', True),     # batch before 17:30
    ('2026-12-10 16:35', '2026-12-10 23:00', True),     # DWC... keep an early stamp
    ('2026-12-14 16:00', '2026-12-15 03:15', True),     # stamped exactly at the close
    ('2026-12-24 17:06', '2026-12-24 22:22', True),     # short day
    ('2026-12-24 14:15', '2026-12-25 03:21', True),
    ('2026-12-24 12:29', '2026-12-24 12:29', False),    # midday run
    ('2026-12-24 12:29', '2026-12-25 03:21', False),    # a midday value that never got updated
    ('2026-12-10 15:59', '2026-12-10 23:00', False),
    ('2026-12-11 16:35', '2026-12-11 16:36', False),    # before the evening batch
    ('2026-12-11 16:35', '2026-12-11 18:40', False),    # DWC... came at 18:41 that day
])
def test_is_final(updated, fetched, final):
    assert md._is_final(ny(updated).tz_localize(None).normalize(), ny(updated), ny(fetched)) is final


def test_no_time_is_not_final():
    assert not md._is_final(pd.Timestamp('2026-12-10'), pd.NaT, ny('2026-12-11 03:00'))


@pytest.mark.parametrize('day, hour', [('2026-12-24', 13), ('2026-11-27', 13), ('2026-07-03', 13), ('2026-11-20', 16),
                                       ('2026-12-23', 16), ('2027-07-02', 16)])
def test_session_close(day, hour):
    assert md._session_close(pd.Timestamp(day)).hour == hour


def test_partial_never_replaces_final(monkeypatch):
    r = md.IndexDataRetriever.__new__(md.IndexDataRetriever)
    r.corrections = []

    def bar(close, at, now):
        monkeypatch.setattr(md, '_trading_day_before', lambda d: None)
        t = ny(now)
        df = pd.DataFrame({'Close': [close]}, index=pd.DatetimeIndex(['2026-12-10'], name='Date'))
        monkeypatch.setattr(md, '_is_final', lambda d, u, f, real=REAL: real(d, u, t))
        return df, {'regularMarketTime': ny(at)}
    d, m = bar(10.0, '2026-12-10 12:30', '2026-12-10 12:31')
    a = r._merge_daily(None, d, m, 'X')
    assert a.Status.tolist() == ['partial']
    d, m = bar(11.0, '2026-12-10 16:35', '2026-12-10 23:00')
    b = r._merge_daily(a, d, m, 'X')
    assert (b.Close.tolist(), b.Status.tolist()) == ([11.0], ['final'])
    d, m = bar(10.5, '2026-12-10 12:30', '2026-12-10 23:30')
    c = r._merge_daily(b, d, m, 'X')
    assert (c.Close.tolist(), c.Status.tolist()) == ([11.0], ['final'])


REAL = md._is_final
