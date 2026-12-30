# Outside-service response fixtures (ROADMAP ENG-11)

Trimmed copies of what the price and listing sources send back, in the shapes
the parsers read. `tests/test_external_fixtures.py` runs the real parsers on
them, so a parser change that would stop reading these is caught in CI.

They are hand-trimmed to the parts the parsers use (no personal data, no real
addresses). When a source changes its format and a refresh starts failing in
production, save the new response here (trimmed the same way), add a case to
the test, and fix the parser until both the old and new files pass.

| File | Source | Read by |
|---|---|---|
| `tsp_close.csv` | `https://api.dailytsp.com/close?csv=true` | `StockPriceService._parse_tsp_latest_row`, `_parse_tsp_history` |
| `yahoo_info.json` | yfinance `Ticker(...).info` | `StockPriceService._fetch_price_sync` |
| `yahoo_info_delisted.json` | `info` for a ticker Yahoo no longer quotes (NaN prices) | same |
| `yahoo_history.csv` | yfinance `Ticker(...).history(interval="1d")` | `CalculationService._index_closes_sync` |
| `zillow_apollo.html` | Zillow listing page, Apollo cache script | `PropertyValuationService.fetch_zillow_estimate` |
| `zillow_next_data.html` | Zillow listing page, `__NEXT_DATA__` | same |
| `redfin_listing.html` | Redfin listing page | `PropertyValuationService.fetch_redfin_estimate` |
