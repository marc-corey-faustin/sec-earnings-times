"""Historical earnings release times from SEC filings.

    from sec_earnings_times import earnings_dates
    earnings_dates("AAPL", user_agent="Your Name your@email.com")

For each 10-Q or 10-K a company filed, this finds the earnings release that came before it
(usually an 8-K with Item 2.02) and returns when the SEC made it public and the first NYSE
session that closed after that.

The SEC time means "public no later than." A company can put out its press release earlier
than it files the 8-K, never later. See the README for how the release is picked and the limits.
"""
import io
import os
import re
import time

import lxml.html
import pandas as pd
import pandas_market_calendars as mcal
import requests

__all__ = ["earnings_dates"]
__version__ = "0.1.0"

ET = "America/New_York"
BEFORE, AFTER = pd.Timedelta(days=60), pd.Timedelta(days=2)  # 8-K window around each 10-Q / 10-K
HEAD_CHARS = 2500  # how much of the press release to read
MIN_GAP = 0.15  # seconds between SEC requests: under 7 a second (the SEC limit is 10)
COLUMNS = ["period_end", "accepted_et", "public_et", "reaction_day", "form", "how", "url"]

# Press release headlines. Page text often runs words together ("ResultsSan Mateo"),
# so most patterns skip word boundaries.
RESULT = re.compile(
    r"(reports?|reported|announces?|announced|posts?|delivers?)[^.]{0,150}?(results|earnings|revenue|sales)"
    r"|(first|second|third|fourth|q[1-4]|full[- ]year|year[- ]end|fiscal)[^.]{0,80}?(results|earnings)"
    r"|supplemental[^.]{0,60}?quarter ended"
)
NOT_RESULT = re.compile(
    r"preliminary|preview|recast|\bdates?\b|schedul|(will|to) (report|release|announce|host|post|publish)"
)
# A headline sits before its dateline ("Nashville, Tenn., July 14, 2026 - ...").
DATELINE = re.compile(
    r"(january|february|march|april|may|june|july|august|september|october|november|december)"
    r"\.?\s+\d{1,2},\s+\d{4}"
)


def earnings_dates(ticker, start="2024-06-01", user_agent=None):
    """Earnings releases for one company, oldest first, as a pandas DataFrame.

    ticker: stock ticker ("AAPL", "BRK.B") or SEC CIK number (320193) for companies that
        are no longer listed.
    start: only filings from this date on. The default is where the accuracy test started;
        earlier years work but were not tested.
    user_agent: your name and email, e.g. "Jane Doe jane@example.com". The SEC requires it.
        If not given, the SEC_USER_AGENT environment variable is used.

    Columns:
        period_end    last day of the quarter or year the release covers (empty for the newest
                      release when its 10-Q / 10-K isn't filed yet)
        accepted_et   when EDGAR accepted the filing, US Eastern
        public_et     the release was public no later than this. Same as accepted_et, except
                      filings EDGAR held until 6:00 AM the next business day.
        reaction_day  first NYSE session that closed after public_et: the first daily bar
                      that can reflect the news
        form          form type of the filing used (8-K, 8-K/A, or 10-Q / 10-K)
        how           which rule picked it (see README)
        url           the filing on sec.gov
    """
    ua = user_agent or os.environ.get("SEC_USER_AGENT")
    if not ua or "@" not in ua:
        raise ValueError(
            "The SEC needs your name and email. Pass user_agent='Your Name your@email.com' "
            "or set the SEC_USER_AGENT environment variable."
        )
    cik = _cik(ticker, ua)
    heads = {}

    def head(acc):
        if acc not in heads:
            heads[acc] = _release_head(cik, acc, ua)
        return heads[acc]

    picks = _pick_releases(_filings(cik, start, ua), head)
    return _table(picks, cik)


def _pick_releases(f, head):
    """Rule v2 from the sec-earnings-check research, unchanged.

    f: the company's filings (columns form, items, accessionNumber, filingDate, reportDate, et).
    head: function from accession number to the press release's opening text.
    For each 10-Q or 10-K (in time order), look at 8-Ks from 60 days before it to 2 days after:
      1. 8-Ks with Item 2.02 whose headline reads like results: the latest.
      2. Else 8-Ks with Item 2.02: the latest.
      3. Else (filing tagged wrong) any 8-K or 8-K/A whose headline reads like results: the earliest.
      4. Else the 10-Q / 10-K itself was the first public results.
    A filing picked for one report can't be picked again for the next.
      5. 2.02 filings after the newest 10-Q / 10-K: only the latest one with a results headline.
    """
    eightk = f[f["form"].isin(["8-K", "8-K/A"])].copy()
    eightk["is_202"] = (eightk["form"] == "8-K") & eightk["items"].str.contains("2.02", regex=False)
    reports = f[f["form"].isin(["10-Q", "10-K"])].sort_values("et")

    def results_like(df):
        return df[df["accessionNumber"].map(lambda a: _looks_like_release(head(a)))]

    picks, used = [], set()
    for _, p in reports.iterrows():
        win = eightk[(eightk["et"] >= p["et"] - BEFORE) & (eightk["et"] <= p["et"] + AFTER)]
        win = win[~win["accessionNumber"].isin(used)]
        c202 = win[win["is_202"]]
        rel = results_like(c202)
        if not rel.empty:
            pick, how = rel.sort_values("et").iloc[-1], "2.02 + results headline"
        elif not c202.empty:
            pick, how = c202.sort_values("et").iloc[-1], "2.02, headline unclear"
        else:
            rel = results_like(win)
            if not rel.empty:
                pick, how = rel.sort_values("et").iloc[0], "fallback: other 8-K with results headline"
            else:
                pick, how = p, "no earnings 8-K: the 10-Q/10-K itself"
        used.add(pick["accessionNumber"])
        picks.append((p["reportDate"], pick, how))

    tail = eightk[eightk["is_202"] & (eightk["et"] > reports["et"].max() + AFTER)]
    rel = results_like(tail[~tail["accessionNumber"].isin(used)])
    if not rel.empty:
        picks.append((None, rel.sort_values("et").iloc[-1], "newest quarter, results headline"))
    return picks


def _looks_like_release(text):
    """True if the headline area reads like quarterly or annual results."""
    if not text:
        return False
    t = text.lower()
    # Up to 300 characters past the first dateline (some releases put the date before the
    # headline). With no dateline in the first 1,500 characters, the first 800.
    m = DATELINE.search(t, 0, 1500)
    area = t[:m.end() + 300] if m else t[:800]
    return bool(RESULT.search(area)) and not NOT_RESULT.search(area)


def _table(picks, cik):
    rows = []
    for period_end, pick, how in picks:
        accepted = pick["et"]
        # EDGAR holds most filings sent after 5:30 PM ET until 6:00 AM the next business day and
        # gives them that day's filing date. The filing date is the SEC's own call, so use it.
        if pick["filingDate"] > accepted.strftime("%Y-%m-%d"):
            public = pd.Timestamp(pick["filingDate"] + " 06:00", tz=ET)
        else:
            public = accepted
        acc = pick["accessionNumber"]
        rows.append({
            "period_end": period_end or None,
            "accepted_et": accepted,
            "public_et": public,
            "form": pick["form"],
            "how": how,
            "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{acc}-index.htm",
        })
    out = pd.DataFrame(rows, columns=[c for c in COLUMNS if c != "reaction_day"])
    out["period_end"] = pd.to_datetime(out["period_end"])
    out = out.sort_values("accepted_et", ignore_index=True)
    out.insert(3, "reaction_day", _reaction_days(out["public_et"]))
    return out


def _reaction_days(times):
    """First NYSE session whose close is after each time."""
    if times.empty:
        return pd.Series([], dtype="datetime64[ns]")
    sched = mcal.get_calendar("XNYS").schedule(
        start_date=times.min().date(), end_date=times.max().date() + pd.Timedelta(days=14)
    )
    closes = sched["market_close"].dt.tz_convert(ET)
    idx = closes.searchsorted(times, side="right")
    return pd.Series(pd.to_datetime(closes.index[idx]), index=times.index)


# ---- SEC access ----

def _cik(ticker, ua):
    """Ticker or CIK number to CIK number."""
    t = str(ticker).strip().upper()
    if t.isdigit():
        return int(t)
    t = t.replace(".", "-")  # the SEC lists BRK.B as BRK-B
    data = _get("https://www.sec.gov/files/company_tickers.json", ua).json()
    for row in data.values():
        if row["ticker"].upper() == t:
            return int(row["cik_str"])
    raise ValueError(f"{ticker} is not in the SEC ticker list. For a delisted company, pass its CIK number.")


def _filings(cik, start, ua):
    """The company's filings since start, with acceptance time in US Eastern (column et)."""
    sub = _get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json", ua).json()
    pages = [pd.DataFrame(sub["filings"]["recent"])]
    for extra in sub["filings"].get("files", []):  # older filings live in extra pages
        if extra["filingTo"] >= start:
            pages.append(pd.DataFrame(_get(f"https://data.sec.gov/submissions/{extra['name']}", ua).json()))
    f = pd.concat(pages, ignore_index=True)
    f = f[f["filingDate"] >= start].copy()
    f["et"] = pd.to_datetime(f["acceptanceDateTime"], utc=True).dt.tz_convert(ET)  # the SEC gives UTC
    return f


def _release_head(cik, acc, ua):
    """Opening text of the filing's press release (first EX-99 exhibit). "" if it has none."""
    base = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}"
    table = pd.read_html(io.StringIO(_get(f"{base}/{acc}-index.htm", ua).text))[0]
    ex = table[table["Type"].astype(str).str.upper().str.startswith("EX-99")]
    if ex.empty:
        return ""
    doc = str(ex.iloc[0]["Document"]).split()[0]
    if doc.lower().endswith((".htm", ".html")):
        text = lxml.html.fromstring(_get(f"{base}/{doc}", ua).content).text_content()
    elif doc.lower().endswith(".txt"):
        text = _get(f"{base}/{doc}", ua).text
    else:
        return ""  # PDF or image exhibit
    return re.sub(r"\s+", " ", text).strip()[:HEAD_CHARS]


_session = requests.Session()
_last_request = 0.0


def _get(url, ua):
    """GET from the SEC, at most one request every MIN_GAP seconds. Waits and retries on 429."""
    global _last_request
    for attempt in range(4):
        wait = _last_request + MIN_GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_request = time.monotonic()
        r = _session.get(url, headers={"User-Agent": ua}, timeout=30)
        if r.status_code == 429 and attempt < 3:
            time.sleep(10 * (attempt + 1))
            continue
        if r.status_code == 403:
            raise requests.HTTPError(
                f"The SEC refused {url} (403). Check that user_agent has your name and email.", response=r
            )
        r.raise_for_status()
        return r
