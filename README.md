# voi-koinly-exporter
Export Voi Network wallet transactions to Koinly-compatible CSV with historical price data.

VOI → Koinly Export Tool

Exports a Voi Network wallet to a Koinly-compatible CSV including historical USD prices.

Supports:

AVM inner transactions

grouped transactions

staking reward labeling

CoinGecko historical price lookup

local price caching

continuous daily price series

Installation pip install -r requirements.txt Usage

Edit the wallet in the script:

WALLET = "YOUR_WALLET_ADDRESS"

Run:

python voi_to_koinly.py

Outputs:

koinly_voi_export.csv voi_prices_filled.csv voi_usd_price_cache.csv

Import the CSV into Koinly.

Features

✔ Correct cost basis handling ✔ Groups inner transactions ✔ Identifies node staking rewards ✔ Historical VOI USD pricing ✔ Local price cache for fast re-runs

Limitations

Currently exports VOI only

VSA / ARC200 tokens not included yet
