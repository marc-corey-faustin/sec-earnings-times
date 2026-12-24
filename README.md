# sec-earnings-times

Free historical earnings release times, straight from SEC filings.

For every quarter, `earnings_dates()` finds the company's earnings release on EDGAR and tells you when it was public and the first trading day that could react to it. That is the date a backtest needs.

```python
from sec_earnings_times import earnings_dates

df = earnings_dates("AAPL", user_agent="Your Name your@email.com")
print(df.drop(columns="url").tail(2))
```

```
  period_end               accepted_et                 public_et reaction_day form                      how
8 2026-06-27 2026-07-30 16:30:28-04:00 2026-07-30 16:30:28-04:00   2026-07-31  8-K  2.02 + results headline
9 2026-09-26 2026-11-02 16:30:23-05:00 2026-11-02 16:30:23-05:00   2026-11-03  8-K  2.02 + results headline
```

## Install

```
pip install git+https://github.com/marc-corey-faustin/sec-earnings-times
```

## Your name and email

The SEC asks every program that downloads from EDGAR to say who is asking. Pass your own name and email as `user_agent`, or set it once:

```
export SEC_USER_AGENT="Your Name your@email.com"
```

The library stays under 7 requests a second (the SEC limit is 10). One company with the default start date takes about 20 to 40 requests, so 3 to 7 seconds.

## What you get

One row per earnings release, oldest first.

| Column | Meaning |
|---|---|
| `period_end` | Last day of the quarter or year the release covers. Empty for the newest release when its 10-Q or 10-K isn't filed yet. |
| `accepted_et` | When EDGAR accepted the filing, US Eastern. The SEC lists it in UTC; this is converted. |
| `public_et` | The release was public no later than this. Same as `accepted_et`, except for filings EDGAR held overnight (below). |
| `reaction_day` | First NYSE session that closed after `public_et`. The first daily bar that can show the news. |
| `form` | The filing used: `8-K`, `8-K/A`, or the `10-Q` / `10-K` itself. |
| `how` | Which rule picked it (below). |
| `url` | The filing on sec.gov. |

Arguments:

- `ticker`: a ticker like `"AAPL"` or `"BRK.B"`, or a CIK number like `320193`. Use the CIK for companies that are no longer listed, since the SEC ticker list only has current tickers.
- `start`: only filings from this date on. Default `"2024-06-01"`, where the accuracy test started. Earlier dates work but haven't been tested.
- `user_agent`: your name and email.

## "Public no later than"

The SEC time is the latest the news could have come out. It is never earlier than the release. Most companies send their press release and their 8-K within minutes of each other, so the time is close. Some don't:

- **Filed hours after the release.** Universal Health Services releases after the close and files the 8-K the next morning. The time is late, but the reaction day is still right.
- **Filed after the close on a pre-market release day.** Heritage Financial (HFWA) released at 8:00 AM on Apr 23, 2026 and filed the 8-K after 5 PM. The reaction day comes out one session late. This happened 2 times in 1,569 checked releases.
- **Held overnight by EDGAR.** EDGAR keeps most filings sent after 5:30 PM ET until 6:00 AM the next business day, and gives them that day's filing date. `public_et` uses that date. PepsiCo, for example, files around 6 PM the night before its release.
- **Weekend releases.** Berkshire Hathaway releases on Saturdays and files on Monday or later. Its reaction day can come out late.

Because the SEC time can trail the release, a "before the open" or "after the close" label built from it is off for about 5% of releases. That's why this gives the reaction day, not a label.

## How the release is picked

A company files several kinds of 8-K with Item 2.02 (results): the real release, but also preliminary numbers, earnings date announcements, deliveries reports. For each 10-Q or 10-K, the library looks at 8-Ks from 60 days before it to 2 days after it and picks:

1. **`2.02 + results headline`**: the latest 2.02 filing whose press release headline reads like results. Headlines with words like preliminary, preview, recast, date or "will report" are skipped.
2. **`2.02, headline unclear`**: else the latest 2.02 filing.
3. **`fallback: other 8-K with results headline`**: else, for filings the company tagged wrong, the earliest 8-K whose headline reads like results.
4. **`no earnings 8-K: the 10-Q/10-K itself`**: else the 10-Q or 10-K was the first public results (EchoStar does this).
5. **`newest quarter, results headline`**: after the newest 10-Q or 10-K, only a 2.02 with a clear results headline.

A filing picked for one quarter can't be picked again for the next.

## How accurate it is

Tested on 200 random S&P 500 and S&P 600 companies in 4 samples, 1,571 earnings from June 2024 to November 2026, against Yahoo Finance. The rule was frozen before the last sample.

- Same reaction day as Yahoo: 1,560 of 1,571 (99.3%).
- 9 disagreed. Checked against the press releases: Yahoo was wrong 6 times, the SEC 2 times (HFWA, above), and 1 couldn't be checked.
- 2 had no pick: a preliminary release Yahoo counts as the release (Victoria's Secret, Jun 3, 2025) and a company acquired before its last release (Navient).

It also finds releases Yahoo is missing, like FedEx on Mar 19, 2026.

## How this compares

I built this because I couldn't find a free tool that gives the time of each release, for any company, with the right 8-K picked.

| Tool | What you get | What's missing |
|---|---|---|
| [yfinance](https://github.com/ranaroussi/yfinance) `get_earnings_dates` | Yahoo's dates and times | In the test above, Yahoo was wrong 6 times and missed some releases, like FedEx on Mar 19, 2026. |
| [stocks-earnings-dates](https://pypi.org/project/stocks-earnings-dates/) | Dates from SEC 8-Ks for the S&P 500 and the top 100 Nasdaq stocks | No time of day. The data is a bundled file that isn't updated automatically. It keeps the first Item 2.02 filing in a 60-day window, which can be a preliminary release or a date announcement. |
| [edgartools](https://edgartools.readthedocs.io/en/latest/eightk-filings/) | Reads one 8-K at a time, including Item 2.02 and its press release | No history per quarter, and no pick of the real release when a company files several 2.02s. |
| Paid data APIs | Release times, on paid plans | [API Ninjas](https://api-ninjas.com/apis/earningscalendar), for one, keeps its SEC 8-K times on its Business tier. |

## Limits

- US companies that file 8-K, 10-Q and 10-K. Foreign companies that file 6-K and 20-F aren't covered.
- 10-KT transition reports (a changed fiscal year) aren't used to anchor a quarter yet.
- Tested on filings from June 2024 on.

## Tests

The tests run on saved SEC files, with no network:

```
pip install -e ".[test]"
pytest
```

## License

MIT

## How this was built

Built with Claude, Anthropic's AI.
