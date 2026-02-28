# voi_to_koinly.py
#
# VOI-only exporter for Koinly (Voi Network / AVM fork).
# - Exports ONLY $VOI movements (payments) for a single wallet.
# - Groups INNER transactions correctly by parent top-level txid.
# - Marks staking rewards (node running) when sender == STAKING_SENDER as Label="Reward".
# - Fetches VOI USD prices from CoinGecko (/history) to build a continuous daily series.
# - CACHES the FILLED daily series locally so you only pull once across wallets/runs.
# - Includes spinner while collecting prices.
#
# Outputs:
#   koinly_voi_export.csv
#   voi_prices_filled.csv
#   voi_usd_price_cache.csv   (local cache shared across wallets)
#
# requirements:
# pip install requests pandas

import os
import requests
import pandas as pd
from datetime import datetime, timedelta, date
import time
import threading
import itertools
import sys
from typing import Optional, Dict, List

# =============================
# CONFIG
# =============================

VOI_INDEXER = "https://mainnet-idx.voi.nodely.dev"

WALLET = "YOUR_WALLET_HERE"
STAKING_SENDER = "CAGQDUFUPI6WAQCIQZHPHMX2Z7KACAKZWOMI4R72JV24U4AVAJTGCHA2BE"

OUTPUT_FILE = "koinly_voi_export_"+ WALLET +".csv"
PRICE_OUTPUT_FILE = "voi_prices_filled.csv"

PRICE_CACHE_FILE = "voi_usd_price_cache.csv"

COINGECKO_ID = "voi-network"

PRICE_FALLBACK_DAYS = 14
COINGECKO_SLEEP_SECONDS = 1.0  # keep as requested

# =============================
# GLOBALS
# =============================

loading = False

# Cache: ISO date "YYYY-MM-DD" -> price float (USD)
daily_price_cache: Dict[str, float] = {}

# =============================
# SPINNER
# =============================

def spinner():
    for c in itertools.cycle(['|', '/', '-', '\\']):
        if not loading:
            break
        sys.stdout.write('\rCollecting price data... please wait ' + c)
        sys.stdout.flush()
        time.sleep(0.2)
    sys.stdout.write('\rPrice collection complete!                \n')

# =============================
# CACHE IO
# =============================

def load_price_cache():
    global daily_price_cache
    if not os.path.exists(PRICE_CACHE_FILE):
        daily_price_cache = {}
        return
    try:
        df = pd.read_csv(PRICE_CACHE_FILE)
        m: Dict[str, float] = {}
        for _, r in df.iterrows():
            d = str(r["Date"]).strip()
            p = float(r["Price_USD"])
            # store only sane positives
            if d and p > 0:
                m[d] = p
        daily_price_cache = m
        print(f"Loaded price cache: {len(daily_price_cache)} days from {PRICE_CACHE_FILE}")
    except Exception as e:
        print(f"Warning: could not read {PRICE_CACHE_FILE}: {e}")
        daily_price_cache = {}

def save_price_cache():
    if not daily_price_cache:
        return
    df = pd.DataFrame([{"Date": d, "Price_USD": p} for d, p in sorted(daily_price_cache.items())])
    df.to_csv(PRICE_CACHE_FILE, index=False)
    print(f"Saved price cache: {len(daily_price_cache)} days to {PRICE_CACHE_FILE}")

# =============================
# HTTP helpers
# =============================

def http_get_json(url: str) -> dict:
    r = requests.get(url, timeout=60)
    r.raise_for_status()
    return r.json()

# =============================
# FETCH TRANSACTIONS
# =============================

def fetch_top_level_transactions() -> List[dict]:
    txns: List[dict] = []
    next_token = None

    print("Fetching transactions...")

    while True:
        url = f"{VOI_INDEXER}/v2/transactions?address={WALLET}&limit=1000"
        if next_token:
            url += f"&next={next_token}"

        data = http_get_json(url)
        batch = data.get("transactions", [])

        for t in batch:
            if t.get("parent-transaction-id"):
                continue
            txns.append(t)

        next_token = data.get("next-token")
        if not next_token:
            break

    print(f"Top-level transactions fetched: {len(txns)}")
    return txns

# =============================
# CoinGecko price lookup
# =============================

def _coingecko_history_price_ddmmyyyy(date_key_ddmmyyyy: str) -> Optional[float]:
    url = f"https://api.coingecko.com/api/v3/coins/{COINGECKO_ID}/history?date={date_key_ddmmyyyy}"
    r = requests.get(url, timeout=60)
    if r.status_code != 200:
        return None
    data = r.json()
    try:
        return float(data["market_data"]["current_price"]["usd"])
    except Exception:
        return None

def _coingecko_spot_price() -> Optional[float]:
    url = f"https://api.coingecko.com/api/v3/simple/price?ids={COINGECKO_ID}&vs_currencies=usd"
    r = requests.get(url, timeout=60)
    if r.status_code != 200:
        return None
    data = r.json()
    try:
        return float(data[COINGECKO_ID]["usd"])
    except Exception:
        return None

def fetch_price_for_date_with_fallback(d: date) -> Optional[float]:
    """
    Fetch a usable price for date d via /history.
    If missing, search backwards up to PRICE_FALLBACK_DAYS.
    """
    for i in range(0, PRICE_FALLBACK_DAYS + 1):
        dd = d - timedelta(days=i)
        p = _coingecko_history_price_ddmmyyyy(dd.strftime("%d-%m-%Y"))
        time.sleep(COINGECKO_SLEEP_SECONDS)
        if p is not None:
            return p
    return None

def build_daily_price_series_cached(start_d: date, end_d: date) -> Dict[str, float]:
    """
    Build continuous daily prices start_d..end_d inclusive.
    Uses local cache first; only calls CoinGecko for days missing from cache.
    IMPORTANT: After building the *filled* series, we write ALL days back into cache
    so the same range will be instant on future runs.
    """
    # figure which exact days are missing from cache
    missing = []
    dcur = start_d
    while dcur <= end_d:
        k = dcur.isoformat()
        if k not in daily_price_cache:
            missing.append(dcur)
        dcur += timedelta(days=1)

    if missing:
        print(f"Daily price series needs {len(missing)} missing days from CoinGecko (will be cached).")
    else:
        print("Daily price series fully covered by cache (0 missing days).")

    # raw map (may contain None for missing even after fetch attempts)
    raw: Dict[str, Optional[float]] = {}

    # seed raw from cache
    dcur = start_d
    while dcur <= end_d:
        k = dcur.isoformat()
        raw[k] = daily_price_cache.get(k)
        dcur += timedelta(days=1)

    # fetch only truly missing cache days
    for dmiss in missing:
        k = dmiss.isoformat()
        p = fetch_price_for_date_with_fallback(dmiss)
        # if still missing and it's the final day, use spot as last resort
        if p is None and dmiss == end_d:
            p = _coingecko_spot_price()
        raw[k] = p

    # forward-fill
    filled: Dict[str, float] = {}
    last: Optional[float] = None
    for k in sorted(raw.keys()):
        p = raw[k]
        if p is not None:
            last = float(p)
            filled[k] = last
        else:
            if last is not None:
                filled[k] = last

    if not filled:
        raise RuntimeError("Could not fetch any VOI price data from CoinGecko.")

    # backfill leading gaps using first known
    first_day = start_d.isoformat()
    if first_day not in filled:
        first_known_day = min(filled.keys())
        first_price = filled[first_known_day]
        dcur = start_d
        while dcur.isoformat() < first_known_day:
            filled[dcur.isoformat()] = first_price
            dcur += timedelta(days=1)

    # ensure all days exist (should now)
    dcur = start_d
    while dcur <= end_d:
        k = dcur.isoformat()
        if k not in filled:
            # fallback: previous day
            prev = (dcur - timedelta(days=1)).isoformat()
            filled[k] = filled.get(prev, list(filled.values())[0])
        dcur += timedelta(days=1)

    # ✅ CRITICAL FIX: persist the FILLED price for EVERY day into cache
    for k, p in filled.items():
        daily_price_cache[k] = float(p)

    return dict(sorted(filled.items()))

# =============================
# INNER TX RECURSION (VOI payments only)
# =============================

def iter_all_nested(tx: dict):
    stack = [tx]
    while stack:
        cur = stack.pop()
        yield cur
        for itx in (cur.get("inner-txns", []) or []):
            stack.append(itx)

def compute_net_voi_delta_for_parent(parent_tx: dict) -> float:
    net = 0.0

    # Fold fee into outflow
    if parent_tx.get("sender") == WALLET:
        fee_voi = parent_tx.get("fee", 0) / 1_000_000
        if fee_voi:
            net -= fee_voi

    for t in iter_all_nested(parent_tx):
        ptx = t.get("payment-transaction")
        if not ptx:
            continue

        amt = ptx.get("amount", 0) / 1_000_000
        sender = t.get("sender")
        receiver = ptx.get("receiver")

        if receiver == WALLET:
            net += amt
        if sender == WALLET:
            net -= amt

    return net

# =============================
# BUILD CSV
# =============================

def build_csv(top_level_txs: List[dict]):
    rows: List[dict] = []

    tx_dates = [datetime.utcfromtimestamp(tx["round-time"]).date() for tx in top_level_txs]
    start_d = min(tx_dates)
    end_d = max(datetime.utcnow().date(), max(tx_dates))

    print("Please wait while collecting price data...")

    global loading
    loading = True
    t_spin = threading.Thread(target=spinner)
    t_spin.start()

    try:
        price_by_date = build_daily_price_series_cached(start_d, end_d)

        for tx in top_level_txs:
            ts = tx["round-time"]
            tx_day = datetime.utcfromtimestamp(ts).date().isoformat()
            date_str = datetime.utcfromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")

            net = compute_net_voi_delta_for_parent(tx)

            if abs(net) < 1e-12:
                continue

            sent_amount = ""
            received_amount = ""
            if net < 0:
                sent_amount = abs(net)
            else:
                received_amount = net

            label = ""
            description = ""
            if tx.get("sender") == STAKING_SENDER and net > 0:
                label = "Reward"
                description = "Node running staking reward"

            price = price_by_date.get(tx_day)
            net_worth_amt = ""
            net_worth_ccy = ""
            if price is not None:
                qty = received_amount if received_amount else sent_amount
                if qty:
                    net_worth_amt = float(qty) * float(price)
                    net_worth_ccy = "USD"

            rows.append({
                "Date": date_str,
                "Sent Amount": sent_amount,
                "Sent Currency": "VOI" if sent_amount else "",
                "Received Amount": received_amount,
                "Received Currency": "VOI" if received_amount else "",
                "Fee Amount": "",
                "Fee Currency": "",
                "Net Worth Amount": net_worth_amt,
                "Net Worth Currency": net_worth_ccy,
                "Label": label,
                "Description": description,
                "TxHash": tx["id"],
            })

        pd.DataFrame(rows).to_csv(OUTPUT_FILE, index=False)
        print("Export complete:", OUTPUT_FILE)
        print("Rows exported:", len(rows))

        pd.DataFrame([{"Date": d, "Price_USD": p} for d, p in price_by_date.items()]) \
            .to_csv(PRICE_OUTPUT_FILE, index=False)
        print("Saved continuous price series:", PRICE_OUTPUT_FILE)

        # Persist cache for next wallet/run
        save_price_cache()

    finally:
        loading = False
        t_spin.join()

# =============================
# MAIN
# =============================

if __name__ == "__main__":
    load_price_cache()
    txs = fetch_top_level_transactions()
    build_csv(txs)