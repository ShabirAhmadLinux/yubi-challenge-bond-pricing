"""Command line: ``python -m bondengine price ...`` and ``python -m bondengine bench ...``."""

from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
import time
from datetime import date
from pathlib import Path

from .engine import RESULT_FIELDS, ROW_ERRORS, Job, price_batch
from .io import parse_bond, parse_quote, read_calendars, read_curve, read_rows
from .pricing import analytics_from_clean_price, settlement_date
from .bond import build_schedule


def _load_job(args: argparse.Namespace) -> Job:
    return Job(
        trade_date=date.fromisoformat(args.trade_date),
        calendars=read_calendars(args.holidays),
        curve=read_curve(args.curve) if args.curve else None,
    )


def cmd_price(args: argparse.Namespace) -> int:
    job = _load_job(args)
    bond_rows = read_rows(args.bonds)
    quote_rows = read_rows(args.quotes)

    started = time.perf_counter()
    results = price_batch(bond_rows, quote_rows, job, workers=args.workers)
    elapsed = time.perf_counter() - started

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=RESULT_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)

    ok = sum(1 for r in results if r["status"] == "OK")
    summary = {
        "trade_date": args.trade_date,
        "quotes": len(results),
        "priced_ok": ok,
        "rejected": len(results) - ok,
        "workers": args.workers,
        "seconds": round(elapsed, 3),
        "quotes_per_second": round(len(results) / elapsed) if elapsed > 0 else None,
        "output": str(out),
    }
    print(json.dumps(summary, indent=2))
    errors = [r for r in results if r["status"] == "ERROR"]
    for r in errors[:10]:
        print(f"  rejected {r['bond_id'] or '<blank>'}: {r['error']}", file=sys.stderr)
    return 0


def cmd_bench(args: argparse.Namespace) -> int:
    """Latency of a single price->yield->risk call, then batch throughput."""
    job = _load_job(args)
    bond_rows = read_rows(args.bonds)
    quote_rows = read_rows(args.quotes)

    bonds = {}
    for row in bond_rows:
        try:
            bond = parse_bond(row)
            cal = job.calendars.get(bond.calendar_name)
            if cal is not None:
                bonds[bond.bond_id] = (bond, build_schedule(bond, cal), cal)
        except ROW_ERRORS:
            continue
    samples = []
    for row in quote_rows:
        try:
            quote = parse_quote(row)
        except ROW_ERRORS:
            continue
        if quote.quote_type != "CLEAN_PRICE" or quote.bond_id not in bonds:
            continue
        bond, flows, cal = bonds[quote.bond_id]
        settle = settlement_date(bond, job.trade_date, cal)
        if not (bond.issue_date <= settle < bond.maturity_date) or quote.value <= 0:
            continue
        samples.append((bond, flows, settle, quote.value))
        if len(samples) >= args.latency_samples:
            break

    latencies_us = []
    for bond, flows, settle, clean in samples:
        t0 = time.perf_counter_ns()
        analytics_from_clean_price(bond, flows, settle, clean)
        latencies_us.append((time.perf_counter_ns() - t0) / 1000)
    latencies_us.sort()
    if not latencies_us:
        print("bench: no valid CLEAN_PRICE quotes to time", file=sys.stderr)
        return 2

    def pct(p: float) -> float:
        return round(latencies_us[min(len(latencies_us) - 1, int(p * len(latencies_us)))], 1)

    throughput = {}
    for workers in sorted({1, args.workers}):
        t0 = time.perf_counter()
        price_batch(bond_rows, quote_rows, job, workers=workers)
        seconds = time.perf_counter() - t0
        throughput[f"workers_{workers}"] = {
            "seconds": round(seconds, 3),
            "quotes_per_second": round(len(quote_rows) / seconds),
        }

    report = {
        "environment": {
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
            "platform": sys.platform,
        },
        "single_call_latency_us (clean price -> yield + full risk)": {
            "samples": len(latencies_us),
            "p50": pct(0.50),
            "p90": pct(0.90),
            "p99": pct(0.99),
            "max": round(latencies_us[-1], 1),
            "mean": round(statistics.fmean(latencies_us), 1),
        },
        "batch_throughput (incl. parsing + schedule build + curve + z-spread)": throughput,
        "batch_size": len(quote_rows),
    }
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="bondengine", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("price", "bench"):
        p = sub.add_parser(name)
        p.add_argument("--bonds", required=True, help="term sheet CSV")
        p.add_argument("--quotes", required=True, help="quotes CSV")
        p.add_argument("--curve", help="zero curve CSV (optional)")
        p.add_argument("--holidays", help="holiday calendar CSV (optional)")
        p.add_argument("--trade-date", required=True, help="YYYY-MM-DD")
        p.add_argument("--workers", type=int, default=1)
        p.add_argument("--out", help="output path")
    sub.choices["price"].set_defaults(func=cmd_price)
    sub.choices["bench"].set_defaults(func=cmd_bench)
    sub.choices["bench"].add_argument("--latency-samples", type=int, default=5000)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "price" and not args.out:
        args.out = "out/results.csv"
    try:
        return args.func(args)
    except (OSError, ValueError, KeyError) as exc:
        # Bad market data, a missing file or a bad trade date is a whole-run
        # problem, so fail fast with a clear message instead of a traceback.
        print(f"bondengine: cannot run: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
