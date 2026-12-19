# funding-to-rss

## Dependencies 

`uv` : install [here](https://docs.astral.sh/uv/getting-started/installation/)

## installation

1. clone the git repository

```sh
git clone git@github.com:La-Forge/funding-to-rss.git
```

2. install the dependencies

```sh
uv sync
```

## launch the web service

Either launch it manually:

```sh
python3 generate_feeds.py
python3 serve_feeds.py 8000
```

or use the `generate_feeds.sh` script to generate the feeds every hour, which can be put in a crontab if necessary : `0 * * * * {path_to_file}`

```sh
sh ./generate_feeds.sh
sh ./start_service.sh
```

## Tests

Tests are written with **pytest** and run in parallel via **pytest-xdist**.

```sh
uv run pytest           # run all offline tests (parallel, no network)
uv run pytest -m live   # live tests only (hits real sites)
uv run pytest -x        # stop on first failure for debugging
```

### Test structure

| Location | What it covers |
|---|---|
| `tests/test_web_scrapper.py` | URL normalisation, pagination loop, `max_pages` guard |
| `tests/test_projetachat.py` | ProjetAchat API parsing, date handling, SIREN cache |
| `tests/test_idf.py` | IDF API parsing, date conversion, pagination |
| `tests/test_serve_feeds.py` | Feed filtering (`?q=`): search syntax, accent-insensitive, Atom/RSS, HTTP 400 |
| `tests/test_scrape_health.py` | Consistency-monitoring alert logic (offline, mocked) |
| `tests/test_workflows.py` | GitHub Actions guard rails (parsed offline) |
| `tests/test_tls_crypto_surface.py` | No reachable OpenSSL CMS/QUIC/AES-GCM-SIV surface (see `SECURITY.md`) |
| `tests/test_bpi_scrapping.py` | **Live only** (`@pytest.mark.live`) — real Bpifrance site |

All network calls are mocked in offline tests. The `tests/conftest.py` fixture
also disables Sentry to prevent network noise during test runs.

### Pre-commit hooks

The repo ships a `.pre-commit-config.yaml` that runs `ruff format`, `ruff --fix`
and `ty` on every commit. Activate it once:

```sh
pre-commit install
```

Then commits are blocked (exit ≠ 0) if `uvx ty check .` reports any issue;
`uvx ruff format .` and `uvx ruff check --fix .` auto-fix / auto-format the code
(and re-stage their changes), so they only fail if an issue cannot be fixed
automatically. Run everything manually with:

```sh
pre-commit run --all-files
```

### CI

- **Push / pull request** — lint (`ruff`) + offline tests (`pytest`) run in CI.
- **Daily (05:30 UTC)** — `monitoring/scrape_health.py` scrapes all 4 live sources,
  checks counts against thresholds, stores history as a GitHub artifact,
  and opens an issue if a scraper breaks or drops sharply.

## Lint & type checking

```sh
uv run ruff check .             # lint whole repo (line-length 100)
uv run ruff check --fix .       # auto-fix safe issues
uvx ty check                    # type checker (modern union syntax)
```


## Searching a feed (`?q=`)

Every feed (`/bpi`, `/gnius`, `/idf`, `/projet-achat`) accepts a `q` parameter. The filtering
is done server-side, so a subscriber only downloads the matching entries.

| Syntax | Meaning |
|---|---|
| `intelligence artificielle` | several words are combined with AND (`AND` can be written out) |
| `"intelligence artificielle"` | exact phrase |
| `IA OR "intelligence artificielle"` | OR (upper case); AND binds tighter than OR |
| `IA -formation` | exclude a word, phrase or group (`-"x y"`, `-(a OR b)`) |
| `maint*` | words starting with `maint` |
| `(a OR b) AND c` | parentheses group |
| `title:solution`, `content:"x y"`, `title:(a OR b)` | restrict to the title or to the description/content (default: both) |

Matching is on **whole words**, ignoring case, accents and a trailing plural `s`/`x`.
Punctuation and apostrophes are separators: `IA` matches "d'IA" and "(IA)" but neither
"HNIA" nor "SOCIAL". An empty or missing `q` returns the full feed. An invalid query (unbalanced
parentheses, dangling `OR`, unterminated quote...) returns HTTP 400 with an explanation, never an
empty feed. A query matching nothing returns a valid Atom feed with 0 entries. Entry ids are
never rewritten, so they are the same with or without a filter.

Example: `https://funding.la-forge.dev/projet-achat?q=(IA OR "intelligence artificielle") AND données`

The engine lives in `feed_search.py`.

## Health check (`/health`)

`GET /health` reports whether the generated feeds are usable: for each feed, the age of its file
and its entry count. It answers **HTTP 200** when every feed is fresh (default: written within
8 hours, override with `FEED_MAX_AGE_HOURS`) and non-empty, and **HTTP 503** otherwise, with the
problem per feed in the JSON body. Point an uptime monitor (e.g. an HTTP monitor in Uptime Kuma)
at it: it catches a disabled or failing generation task, unwritable `feeds/` volume or a scraper
that produced an empty feed, whatever the cause.
