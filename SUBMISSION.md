**Submission Header:** Problem 1 – High-Precision Bond Pricing Engine
**Candidate Name:** Shabir Ahmad Shaik
**Institution & Roll Identifier:** VIT-AP University | 23BCE20100
**GitHub Repository Link:** https://github.com/ShabirAhmadLinux/yubi-challenge-bond-pricing
**Target Commit Hash:** 2b9fa22b07f437bcd2126d1324597ad1016cd541 (this commit's only later change is recording this hash)

## 1. Problem Definition
Turn a term sheet, a quote and market data into the exact settlement amount and risk of a trade, reproducibly, respecting the bond's day count, frequency, business days, month ends and stubs.

## 2. Solution Approach
1. The user supplies CSVs: term sheets, quotes, zero curve, holidays.
2. `make run` validates, schedules and prices every quote into `out/results.csv`.
3. Each quote returns clean and dirty price, accrued interest, YTM, duration, convexity, DV01, yield elasticity, settlement amount, curve price and Z-spread.
4. A bad row becomes `ERROR` with a reason; the rest of the batch still prices.

**Trade-offs:** standard library only (no supply-chain risk, slower than NumPy); float maths (Excel parity to 1e-9) with Decimal money; per-row errors instead of failing the batch.

## 3. User Interface
CLI (`price`, `bench`): CSV in, CSV/JSON out.

## 4. System Architecture & Technical Approach
- **Schedule:** rolled backwards from maturity, each date measured from maturity so the 30th never drifts to the 28th. Only the first period may be a stub. Accrual uses unadjusted dates; payments are business-day adjusted.
- **Price (street convention, as in Excel PRICE):** `dirty = Σ CF_k/(1+y/f)^(w+k)`, where `w = 1 − A/E` is the remaining fraction of the current period. With one flow left, simple interest applies. `clean = dirty − accrued`.
- **Yield:** price strictly falls as yield rises, so the root is bracketed and then solved by Newton's method with the analytic derivative. Out-of-bracket steps fall back to bisection, so it never diverges. Median: 6 price evaluations.
- **Risk:** analytic first and second derivatives give duration and convexity; `DV01 = D_mod·P·1bp`. I read "price elasticity of demand" as price elasticity with respect to yield, `(dP/P)/(dy/y) = −D_mod·y`. True demand elasticity needs order-flow data.
- **Market data:** a linear zero curve gives a curve price and a Z-spread, using the same solver.
- **Structures:** frozen dataclasses, `bisect` lookup, `math.fsum` sums.

## 5. Invariants & Edge Conditions
**Tested invariants:**
- Parity with the Excel `PRICE` (94.63436162) and `YIELD` (6.5%) examples.
- `dirty = clean + accrued`; `0 ≤ accrued ≤ coupon`.
- A par bond prices at 100 on a coupon date; zero-coupon bonds match the closed form.
- Price↔yield round trip to 1e-11; price strictly decreasing in yield.
- DV01 and convexity match finite differences; `0 < D_Mac ≤ time to last flow`.
- Schedules have no gaps; payments fall on business days.
- Output is bit-identical across runs and worker counts.

**Edge and adversarial cases:** 29 February, month ends, stubs, settlement on a coupon date or a day before maturity, negative yields, zero and monthly coupons. Rejected: NaN/infinite or impossible prices, unknown conventions, matured or unissued bonds, duplicate IDs, malformed dates. Hypothesis checks 2,800 random bonds per run; a 28,000-case stress run also passed.

## 6. Empirical Benchmarks
Environment: 2-vCPU Linux container, Python 3.13.18. Book: 10,020 synthetic quotes (seed 42, six conventions), trade date 2026-12-07.

| Metric | Result |
|---|---|
| Price → yield + full risk, one call | p50 18 µs, p90 65 µs, p99 260 µs |
| Batch, 1 process (incl. parsing, curve, Z-spread) | ~5,900 quotes/s |
| Batch, 4 processes | ~8,000 quotes/s |
| Full pipeline after image build | ~15 s |

p99 comes from 40–50-year monthly bonds (500+ flows).

## 7. Trade-Off Analysis & Scalability Limits
Readable pure Python was chosen over raw speed. At 10× the bottlenecks are the per-cash-flow loop, CSV parsing, repeated curve interpolation and in-memory loading. The fixes, in the same order:
- vectorise with NumPy by grouping bonds by flow count, or use a Rust core;
- stream the input in chunks;
- cache discount factors;
- scale stateless workers behind a queue.

Not covered: callable, floating, amortising, odd-last-period and ex-dividend bonds.

## 8. AI Assistance Audit Log
**Tool:** Claude (Anthropic, Opus 5.5). It wrote the implementation, tests and docs from my problem choice and requirements; I reviewed and ran them.

**Flaws found and fixed:**
1. **Zero time left under 30/360.** Settling on the 30th of a period ending on the 31st gave `w = 0`. Price then ignores yield, so no yield can be solved. A Hypothesis test found it. Fix: fall back to actual days.
2. **Schedule drift.** "end − 6M" reference starts turned the 30th into the 28th after February, breaking ICMA coupons. Fix: reuse the previous coupon date; a regression test guards it.
3. **Absurd yields accepted.** A price of 10¹⁵ returned a −199% yield. Fix: a −50% to 1000% sanity band.
4. **Wrong test expectation.** 30/360 US from 28 Feb to 28 Aug was expected to be 180 days; the February rule gives 178.
