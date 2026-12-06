# Yubi Challenge – Problem 1: High-Precision Bond Pricing Engine

A deterministic pricing engine for fixed-rate bonds. It reads term sheets,
market quotes and a zero curve, and returns for every quote: clean and dirty
price, accrued interest, yield to maturity, Macaulay and modified duration,
convexity, DV01, yield elasticity, settlement amount, curve price and
Z-spread.

The engine uses only the Python standard library. The only third-party
packages are test tools (`pytest`, `hypothesis`), pinned in
`requirements-dev.lock`.

## Run it (one command)

```bash
make run
```

This builds the pinned Docker image (`python:3.13.18-slim`) and runs the full
pipeline: generate a 10,000-bond sample book, run the 135-test suite, price
the book and benchmark it. It finishes in about 15 seconds after the image is
built.

Without `make`:

```bash
docker build -t yubi-bond-engine . && docker run --rm yubi-bond-engine
```

Without Docker (needs Python 3.13):

```bash
make local
```

Price your own files:

```bash
PYTHONPATH=src python -m bondengine price \
  --bonds bonds.csv --quotes quotes.csv \
  --curve curve.csv --holidays holidays.csv \
  --trade-date 2026-12-07 --workers 4 --out out/results.csv
```

## Execution flow

```
term sheets (CSV) ──► parse + validate ──► coupon schedule ─┐
                        (io.py, bond.py)    (bond.py)        │
quotes (CSV) ───────► parse + validate ─────────────────────┼─► locate settlement in schedule
                        (io.py)                              │   (accrued, fraction w)
holiday calendars ──► business-day rules (calendars.py) ─────┤          │
zero curve ─────────► ZeroCurve (pricing.py) ────────────────┘          ▼
                                                     price ⇄ yield solver + risk (pricing.py)
                                                                        │
                                       batch engine, one row per quote, errors isolated (engine.py)
                                                                        │
                                                       out/results.csv  +  JSON summary (cli.py)
```

| Module | Responsibility |
|---|---|
| `daycount.py` | ACT/360, ACT/365F, 30/360 US, 30E/360, ACT/ACT-ISDA, ACT/ACT-ICMA |
| `calendars.py` | Holiday calendars (loaded from CSV), Following, Modified Following, Preceding, T+n settlement, month rolling |
| `bond.py` | Validated term sheet; schedule generated backwards from maturity (short first coupon, end-of-month rule) |
| `pricing.py` | Accrued interest, price from yield, yield from price (bracketed Newton), duration, convexity, DV01, curve pricing, Z-spread, money rounding |
| `io.py` | Strict CSV parsing |
| `engine.py` | Batch pricing; optional multi-process; output order and bytes independent of worker count |
| `cli.py` | `price` and `bench` commands |

## Input formats

`bonds.csv`: `bond_id, coupon_rate, frequency, issue_date, maturity_date, day_count, business_day_convention, calendar, settlement_days, end_of_month, redemption`

`quotes.csv`: `bond_id, quote_type (CLEAN_PRICE | YIELD), value, face_amount`

`curve.csv`: `tenor_years, zero_rate` (continuously compounded)

`holidays.csv`: `calendar, date`

All sample data comes from `scripts/generate_sample_data.py` using a seed. It
is synthetic, and about 1% of the rows are deliberately broken to show how
the engine rejects bad input.

## Tests

```bash
make test
```

- `test_daycount.py`: ISDA reference values for every convention, plus the
  30/360 February and 31st rules.
- `test_schedule_calendar.py`: holiday rolling, month-end schedules, no date
  drift after February, stubs, invalid term sheets.
- `test_pricing_reference.py`: exact parity with Excel `PRICE`/`YIELD`,
  closed-form par and zero-coupon results, last-period simple interest,
  Z-spread re-pricing, banker's rounding.
- `test_invariants.py`: Hypothesis property tests over thousands of random
  bonds. Checks dirty = clean + accrued, the price↔yield round trip, strictly
  falling price, analytic DV01 and convexity matching finite differences,
  price bounds and bit-for-bit determinism.
- `test_engine.py`: adversarial rows are rejected without crashing, output
  order is preserved, and parallel output is byte-identical to sequential
  output.
- `test_robustness.py`: fuzzes the batch with random junk rows (missing
  columns, NaN and infinity, malformed dates) and checks that every row
  comes back as OK or ERROR and nothing crashes. Also covers bad curves,
  T+0 settlement on a holiday and clean CLI errors.

See `SUBMISSION.md` for the design write-up.
