"""Tests on saved SEC files. No network: every SEC request is answered from tests/data.

tests/data/sec/            submissions files saved for the sec-earnings-check research (Nov 2026)
tests/data/heads.json      press release openings saved for the same research, by accession number
tests/data/research_picks.json   the releases the research picked (rule v2) for these companies
tests/data/company_tickers.json  the SEC ticker list (Nov 28, 2026), cut down to these companies
tests/data/archives/       one Apple 8-K index page and its press release exhibit
"""
import json
import pathlib

import pandas as pd
import pytest

import sec_earnings_times as lib

DATA = pathlib.Path(__file__).parent / "data"
UA = "Test Person test@example.com"
HEADS = json.loads((DATA / "heads.json").read_text())


class Saved:
    """Stands in for a requests response."""

    def __init__(self, path):
        self.content = path.read_bytes()
        self.text = self.content.decode("utf-8")

    def json(self):
        return json.loads(self.content)


def saved_get(url, ua):
    if url == "https://www.sec.gov/files/company_tickers.json":
        return Saved(DATA / "company_tickers.json")
    if url.startswith("https://data.sec.gov/submissions/"):
        return Saved(DATA / "sec" / url.rsplit("/", 1)[1])
    if url.startswith("https://www.sec.gov/Archives/edgar/data/"):
        return Saved(DATA / "archives" / url.rsplit("/", 1)[1])
    raise AssertionError(f"no saved file for {url}")


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(lib, "_get", saved_get)
    monkeypatch.setattr(lib, "_release_head", lambda cik, acc, ua: HEADS[acc])
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)


def dates(ticker):
    return lib.earnings_dates(ticker, user_agent=UA)


def row_on(df, day):
    hits = df[df["accepted_et"].dt.strftime("%Y-%m-%d") == day]
    assert len(hits) == 1, f"expected one release accepted on {day}, found {len(hits)}"
    return hits.iloc[0]


@pytest.mark.parametrize("ticker", json.loads((DATA / "research_picks.json").read_text()))
def test_same_picks_as_research(ticker):
    expected = json.loads((DATA / "research_picks.json").read_text())[ticker]
    got = [u.rsplit("/", 1)[1].removesuffix("-index.htm") for u in dates(ticker)["url"]]
    assert got == expected


def test_columns_and_types():
    df = dates("AAPL")
    assert list(df.columns) == lib.COLUMNS
    assert str(df["accepted_et"].dt.tz) == "America/New_York"
    assert df["accepted_et"].is_monotonic_increasing
    assert df["url"].iloc[0].startswith("https://www.sec.gov/Archives/edgar/data/320193/")


def test_utc_converted_to_eastern():
    # Apple files at 4:30 PM Eastern, which the SEC lists as 20:30Z in summer and 21:30Z in winter.
    df = dates("AAPL")
    assert set(df["accepted_et"].dt.strftime("%H:%M")) == {"16:30"}


def test_after_close_reacts_next_session():
    r = row_on(dates("AAPL"), "2026-07-30")  # Thursday after the close
    assert r["public_et"] == r["accepted_et"]
    assert r["reaction_day"] == pd.Timestamp("2026-07-31")


def test_filing_held_until_next_business_day():
    # PepsiCo sends its 8-K around 6 PM. EDGAR holds it until 6:00 AM the next business day.
    r = row_on(dates("PEP"), "2026-02-02")
    assert r["accepted_et"].strftime("%H:%M") == "18:12"
    assert r["public_et"] == pd.Timestamp("2026-02-03 06:00", tz="America/New_York")
    assert r["reaction_day"] == pd.Timestamp("2026-02-03")


def test_held_over_a_weekend():
    # EchoStar's 10-Q went in on a Friday night, so it was public Monday morning.
    r = row_on(dates("ECHO"), "2026-05-08")
    assert r["public_et"] == pd.Timestamp("2026-05-11 06:00", tz="America/New_York")
    assert r["reaction_day"] == pd.Timestamp("2026-05-11")


def test_tesla_skips_deliveries_reports():
    # Tesla files a 2.02 for deliveries early in each quarter. The earnings release comes ~3 weeks later.
    df = dates("TSLA")
    assert len(df) == 10
    assert (df["accepted_et"].dt.day >= 15).all()


def test_fedex_picks_june_release_not_july_filing():
    df = dates("FDX")
    days = set(df["accepted_et"].dt.strftime("%Y-%m-%d"))
    assert "2026-06-23" in days and "2026-07-21" not in days
    assert "2026-03-19" in days  # the release Yahoo is missing


def test_skips_outlook_update_before_the_release():
    # Central Garden raised its outlook in a 2.02 on Jul 11, 2025, then released Q3 on Aug 6.
    days = set(dates("CENTA")["accepted_et"].dt.strftime("%Y-%m-%d"))
    assert "2025-08-06" in days and "2025-07-11" not in days


def test_mis_tagged_release_found_by_headline():
    # PTC's Apr 30, 2025 release went out in an 8-K tagged only Item 9.01.
    r = row_on(dates("PTC"), "2025-04-30")
    assert r["how"] == "fallback: other 8-K with results headline"


def test_no_earnings_8k_uses_the_10q():
    df = dates("ECHO")
    assert set(df["how"]) == {"no earnings 8-K: the 10-Q/10-K itself"}
    assert set(df["form"]) == {"10-Q", "10-K"}


def test_newest_quarter_before_its_10q():
    last = dates("DE").iloc[-1]
    assert last["how"] == "newest quarter, results headline"
    assert pd.isna(last["period_end"])
    assert last["reaction_day"] == pd.Timestamp("2026-11-25")


def test_known_limit_late_8k_on_premarket_release():
    # HFWA put out its release at 8:00 AM Apr 23, 2026 but filed the 8-K after 5 PM.
    # The SEC time can only say "public no later than", so the day comes out one session late.
    r = row_on(dates("HFWA"), "2026-04-23")
    assert r["reaction_day"] == pd.Timestamp("2026-04-24")


def test_ticker_forms():
    a = dates("AAPL")
    assert dates(" aapl ").equals(a)
    assert dates(320193).equals(a)
    assert dates("320193").equals(a)
    assert lib._cik("BRK.B", UA) == 1067983


def test_nothing_filed_since_start():
    df = lib.earnings_dates("AAPL", start="2030-01-01", user_agent=UA)
    assert df.empty and list(df.columns) == lib.COLUMNS


def test_unknown_ticker():
    with pytest.raises(ValueError, match="CIK"):
        dates("NOPE")


def test_needs_name_and_email(monkeypatch):
    with pytest.raises(ValueError, match="name and email"):
        lib.earnings_dates("AAPL")
    with pytest.raises(ValueError, match="name and email"):
        lib.earnings_dates("AAPL", user_agent="Just A Name")
    monkeypatch.setenv("SEC_USER_AGENT", UA)
    assert len(lib.earnings_dates("AAPL")) == 10


def test_reaction_days_around_holidays():
    t = pd.Series(pd.to_datetime([
        "2025-11-26 16:05",  # Wednesday before Thanksgiving, after the close: Friday (half day)
        "2025-07-03 13:05",  # after the 1 PM early close, July 4 is a holiday: Monday
        "2025-07-03 12:55",  # before the early close: same day
        "2026-11-27 07:00",  # Friday after Thanksgiving, before the open: same day
        "2025-11-25 16:00",  # exactly at the close: the next session
    ])).dt.tz_localize("America/New_York")
    assert list(lib._reaction_days(t).dt.strftime("%Y-%m-%d")) == [
        "2025-11-28", "2025-07-07", "2025-07-03", "2026-11-27", "2025-11-26"]


def test_headline_check():
    assert lib._looks_like_release("Apple reports fourth quarter results September quarter records")
    assert not lib._looks_like_release("Company announces preliminary fourth quarter results")
    assert not lib._looks_like_release("Company to report third quarter results on November 4, 2026")
    assert not lib._looks_like_release("")


def test_release_head_reads_saved_index_and_exhibit(monkeypatch):
    monkeypatch.undo()  # use the real _release_head ...
    monkeypatch.setattr(lib, "_get", saved_get)  # ... but still no network
    text = lib._release_head(320193, "0000320193-26-000024", UA)
    assert text == HEADS["0000320193-26-000024"]  # same text the research saved
    assert "Apple reports fourth quarter results" in text
    assert lib._looks_like_release(text)


def test_requests_are_spaced(monkeypatch):
    monkeypatch.undo()
    times = []

    class Ok:
        status_code = 200

        def raise_for_status(self):
            pass

    monkeypatch.setattr(lib._session, "get", lambda *a, **k: times.append(lib.time.monotonic()) or Ok())
    for _ in range(5):
        lib._get("https://data.sec.gov/x", UA)
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert min(gaps) >= lib.MIN_GAP - 0.001  # under 10 requests a second
