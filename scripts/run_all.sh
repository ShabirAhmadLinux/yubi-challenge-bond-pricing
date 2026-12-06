#!/bin/sh
# End-to-end run: sample data -> tests -> pricing -> benchmark.
# Used by the Docker image and by `make local`.
set -eu

PY="${PYTHON:-python}"
SEED="${SEED:-42}"
COUNT="${COUNT:-10000}"
TRADE_DATE="${TRADE_DATE:-2026-12-07}"
WORKERS="${WORKERS:-4}"
DATA=data/sample

echo "== 1/4 Generating sample book (seed=$SEED, bonds=$COUNT) =="
"$PY" scripts/generate_sample_data.py --seed "$SEED" --count "$COUNT" --out "$DATA"

echo "== 2/4 Running test suite (unit, reference, invariant, adversarial) =="
"$PY" -m pytest

echo "== 3/4 Pricing the book =="
"$PY" -m bondengine price --bonds "$DATA/bonds.csv" --quotes "$DATA/quotes.csv" \
  --curve "$DATA/curve.csv" --holidays "$DATA/holidays.csv" \
  --trade-date "$TRADE_DATE" --workers "$WORKERS" --out out/results.csv

echo "== 4/4 Benchmark =="
"$PY" -m bondengine bench --bonds "$DATA/bonds.csv" --quotes "$DATA/quotes.csv" \
  --curve "$DATA/curve.csv" --holidays "$DATA/holidays.csv" \
  --trade-date "$TRADE_DATE" --workers "$WORKERS" --out out/benchmark.json

echo "== Done. First rows of out/results.csv: =="
head -n 4 out/results.csv
