import os
import sys
import time
import json
import threading
from dataclasses import dataclass
from typing import List, Dict, Any, Optional, Tuple

import requests
import random
import re
import csv
import pandas as pd
import numpy as np
import tkinter as tk
from tkinter import ttk
from tkinter import messagebox
from tkinter import filedialog

# -----------------------------
# Utilities
# -----------------------------

def log(msg: str) -> None:
    ts = time.strftime('%H:%M:%S')
    line = f"[{ts}] {msg}"
    print(line, flush=True)


def ensure_env_api_key() -> Optional[str]:
    # Try to read CoinMarketCap API Key from env
    # CMC provides a free tier for /cryptocurrency/listings/latest
    # Set env var: CMC_API_KEY
    return os.getenv('CMC_API_KEY')


# -----------------------------
# Config persistence
# -----------------------------

def get_config_path() -> str:
    app_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(app_dir, 'config.json')


def load_config() -> Dict[str, Any]:
    cfg_path = get_config_path()
    try:
        if os.path.exists(cfg_path):
            with open(cfg_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if not isinstance(data, dict):
                    return {}
                return data
    except Exception as e:
        log(f"Failed to load config: {e}")
    return {}


def save_config(data: Dict[str, Any]) -> None:
    cfg_path = get_config_path()
    try:
        with open(cfg_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
        log("Configuration saved.")
    except Exception as e:
        log(f"Failed to save config: {e}")


@dataclass
class CoinScore:
    id: int
    name: str
    symbol: str
    market_cap: float
    price: float
    volume_24h: float
    percent_change_24h: float
    percent_change_7d: float
    score: float
    slug: Optional[str] = None


# -----------------------------
# Data fetch & analysis
# -----------------------------

CMC_API_URL = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
CMC_PUBLIC_API_URL = "https://api.coinmarketcap.com/data-api/v3/cryptocurrency/listing"

# Filtering thresholds (in selected quote currency)
MARKET_CAP_MIN_DEFAULT = 1e8   # 100M
VOLUME_24H_MIN_DEFAULT = 5e6   # 5M

def filter_description(convert: str = 'USD', apply_filter: bool = True) -> str:
    if not apply_filter:
        return "Filter: OFF"
    return (
        f"Filter: market cap > {format_currency(MARKET_CAP_MIN_DEFAULT, convert)} "
        f"and volume 24h > {format_currency(VOLUME_24H_MIN_DEFAULT, convert)}"
    )


def fetch_cmc_public_listings(limit: int = 300, convert: str = 'USD') -> List[Dict[str, Any]]:
    # Public data endpoint used by coinmarketcap.com front-end. No API key required.
    params = {
        'start': 1,
        'limit': limit,
        'convert': convert,
        'sortBy': 'market_cap',
        'sortType': 'desc',
        'cryptoType': 'all',
        'tagType': 'all',
        'audited': 'false',
        # Cache-busting params to avoid CDN-stale responses
        '_ts': str(int(time.time())),
        '_r': str(random.randint(0, 1_000_000)),
    }
    headers = {
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/117.0 Safari/537.36',
        'Cache-Control': 'no-cache',
        'Pragma': 'no-cache',
    }
    log("Requesting listings from CoinMarketCap public endpoint...")
    resp = requests.get(CMC_PUBLIC_API_URL, headers=headers, params=params, timeout=20)
    if resp.status_code != 200:
        raise RuntimeError(f"CMC public API error: {resp.status_code} {resp.text[:200]}")
    payload = resp.json()
    if 'data' not in payload or 'cryptoCurrencyList' not in payload['data']:
        raise RuntimeError(f"Unexpected public response: {json.dumps(payload)[:200]}")
    items = payload['data']['cryptoCurrencyList']
    # Normalize to look like PRO API entries to reuse downstream logic
    normalized = []
    for it in items:
        quotes = it.get('quotes', []) or []
        quote = None
        for q in quotes:
            if str(q.get('name')).upper() == convert.upper():
                quote = q
                break
        if quote is None and quotes:
            quote = quotes[0]
        if quote is None:
            # Skip if no quote data
            continue
        normalized.append({
            'id': it.get('id'),
            'name': it.get('name'),
            'symbol': it.get('symbol'),
            'slug': it.get('slug'),
            'quote': {
                convert.upper(): {
                    'market_cap': quote.get('marketCap'),
                    'price': quote.get('price'),
                    'volume_24h': quote.get('volume24h'),
                    'percent_change_24h': quote.get('percentChange24h'),
                    'percent_change_7d': quote.get('percentChange7d'),
                }
            }
        })
    log(f"Using CoinMarketCap public endpoint (convert={convert}, limit={limit}). Received {len(normalized)} listings.")
    return normalized


def fetch_cmc_listings(limit: int = 300, convert: str = 'USD', api_key: Optional[str] = None) -> Tuple[List[Dict[str, Any]], str]:
    # Try PRO API first if API key is available; fall back to public endpoint
    # Key resolution order:
    # 1) If api_key is explicitly provided:
    #    - if it's an empty string, force PUBLIC
    #    - if it's a non-empty string, use PRO with that key
    # 2) Otherwise, consult config.json (use_api_key + api_key)
    # 3) Finally, fallback to env var CMC_API_KEY
    if api_key is not None:
        key = api_key.strip()
        if key == "":
            key = None
            # Explicitly disabled
        else:
            # Explicitly provided
            pass
    else:
        cfg = load_config()
        cfg_key = (cfg.get('use_api_key') and cfg.get('api_key')) or None
        key = cfg_key or ensure_env_api_key()
    if key:
        log("CMC API key detected; attempting PRO API...")
        headers = {'X-CMC_PRO_API_KEY': key}
        params = {'start': 1, 'limit': limit, 'convert': convert}
        try:
            log("Requesting listings from CoinMarketCap PRO API...")
            resp = requests.get(CMC_API_URL, headers=headers, params=params, timeout=20)
            if resp.status_code == 200:
                data = resp.json()
                if 'data' in data:
                    listings = data['data']
                    log(f"Using CoinMarketCap PRO API (convert={convert}, limit={limit}). Received {len(listings)} listings.")
                    return listings, 'PRO'
                else:
                    log("Unexpected PRO response structure; trying public endpoint...")
            else:
                log(f"PRO API error {resp.status_code}; trying public endpoint...")
        except Exception as e:
            log(f"PRO API request failed ({e}); trying public endpoint...")

    # Fallback to public endpoint
    return fetch_cmc_public_listings(limit=limit, convert=convert), 'PUBLIC'


def compute_scores(listings: List[Dict[str, Any]], convert: str = 'USD', apply_filter: bool = True) -> List[CoinScore]:
    # Create DataFrame for scoring
    records = []
    for item in listings:
        quote = item.get('quote', {}).get(convert.upper(), {})
        records.append({
            'id': item.get('id'),
            'name': item.get('name'),
            'symbol': item.get('symbol'),
            'slug': item.get('slug'),
            'market_cap': quote.get('market_cap'),
            'price': quote.get('price'),
            'volume_24h': quote.get('volume_24h'),
            'percent_change_24h': quote.get('percent_change_24h'),
            'percent_change_7d': quote.get('percent_change_7d'),
        })
    df = pd.DataFrame.from_records(records)

    # Clean and handle missing
    for col in ['market_cap', 'price', 'volume_24h', 'percent_change_24h', 'percent_change_7d']:
        df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0.0)

    # Basic filters to avoid illiquid or micro caps
    if apply_filter:
        df = df[(df['market_cap'] > MARKET_CAP_MIN_DEFAULT) & (df['volume_24h'] > VOLUME_24H_MIN_DEFAULT)]

    if df.empty:
        return []

    # Normalize metrics: higher is better for mcap (to a point), volume, 7d momentum; lower drawdown in 24h is better but use positive momentum
    def zscore(series: pd.Series) -> pd.Series:
        if series.std(ddof=0) == 0:
            return pd.Series(np.zeros(len(series)), index=series.index)
        return (series - series.mean()) / (series.std(ddof=0) + 1e-9)

    df['z_mcap'] = zscore(np.log1p(df['market_cap']))
    df['z_vol'] = zscore(np.log1p(df['volume_24h']))
    df['z_mom7'] = zscore(df['percent_change_7d'])
    df['z_mom24'] = zscore(df['percent_change_24h'])

    # Composite score (tune weights as desired)
    # Favor strong liquidity and positive momentum; mild preference for larger caps for safety
    df['score'] = (
        0.35 * df['z_vol'] +
        0.30 * df['z_mom7'] +
        0.20 * df['z_mom24'] +
        0.15 * df['z_mcap']
    )

    df = df.sort_values('score', ascending=False)

    top = []
    for _, row in df.iterrows():
        top.append(CoinScore(
            id=int(row['id']),
            name=str(row['name']),
            symbol=str(row['symbol']),
            slug=str(row.get('slug')) if 'slug' in row and pd.notna(row.get('slug')) else None,
            market_cap=float(row['market_cap']),
            price=float(row['price']),
            volume_24h=float(row['volume_24h']),
            percent_change_24h=float(row['percent_change_24h']),
            percent_change_7d=float(row['percent_change_7d']),
            score=float(row['score']),
        ))
    return top


# -----------------------------
# GUI & CLI integration
# -----------------------------


def run_analysis(limit: int, convert: str, progress_cb=None, api_key: Optional[str] = None, apply_filter: bool = True) -> List[CoinScore]:
    try:
        if progress_cb:
            progress_cb(5, "Fetching market listings...")
        listings, source = fetch_cmc_listings(limit=limit, convert=convert, api_key=api_key)
        if progress_cb:
            progress_cb(25, f"Data source: CoinMarketCap {source} | {filter_description(convert, apply_filter)}")
        if progress_cb:
            progress_cb(50, f"Fetched {len(listings)} listings. Computing scores...")
        scores = compute_scores(listings, convert=convert, apply_filter=apply_filter)
        if progress_cb:
            progress_cb(85, f"Computed scores for {len(scores)} filtered assets. Sorting...")
        if progress_cb:
            progress_cb(100, "Done.")
        return scores
    except Exception as e:
        log(f"Error during analysis: {e}")
        raise


def format_currency(value: float, currency: str = 'USD') -> str:
    symbol_map = {'USD': '$', 'EUR': '€', 'GBP': '£'}
    symbol = symbol_map.get(currency.upper(), '$')
    if value >= 1e9:
        return f"{symbol}{value/1e9:.2f}B"
    if value >= 1e6:
        return f"{symbol}{value/1e6:.2f}M"
    if value >= 1e3:
        return f"{symbol}{value/1e3:.2f}K"
    return f"{symbol}{value:.2f}"


def build_gui():
    root = tk.Tk()
    root.title('Crypto Top 10 Analyzer')

    main_frame = ttk.Frame(root, padding=10)
    main_frame.grid(row=0, column=0, sticky='nsew')
    root.columnconfigure(0, weight=1)
    root.rowconfigure(0, weight=1)

    # Controls row
    controls_frame = ttk.Frame(main_frame)
    controls_frame.grid(row=0, column=0, sticky='ew')
    main_frame.columnconfigure(0, weight=1)

    ttk.Label(controls_frame, text='Limit:').grid(row=0, column=0, padx=(0,6))
    limit_var = tk.StringVar(value='300')
    limit_entry = ttk.Entry(controls_frame, textvariable=limit_var, width=8)
    limit_entry.grid(row=0, column=1, padx=(0,12))

    ttk.Label(controls_frame, text='Convert:').grid(row=0, column=2, padx=(0,6))
    convert_var = tk.StringVar(value='USD')
    convert_combo = ttk.Combobox(controls_frame, textvariable=convert_var, values=['USD', 'EUR', 'GBP'], width=6, state='readonly')
    convert_combo.grid(row=0, column=3, padx=(0,12))

    # API key toggle and input
    use_key_var = tk.BooleanVar(value=False)
    use_key_chk = ttk.Checkbutton(controls_frame, text='Use API key', variable=use_key_var)
    use_key_chk.grid(row=0, column=4, padx=(0,12))

    api_key_var = tk.StringVar(value='')
    api_key_entry = ttk.Entry(controls_frame, textvariable=api_key_var, width=42, show='*')
    save_key_btn = ttk.Button(controls_frame, text='Save Key')
    # Initially hidden; will be placed when checkbox is ON

    # Show all + Filter toggle
    show_all_var = tk.BooleanVar(value=False)
    show_all_chk = ttk.Checkbutton(controls_frame, text='Show all', variable=show_all_var)
    show_all_chk.grid(row=0, column=7, padx=(0,12))

    apply_filter_var = tk.BooleanVar(value=True)
    apply_filter_chk = ttk.Checkbutton(controls_frame, text='Filter', variable=apply_filter_var)
    apply_filter_chk.grid(row=0, column=8, padx=(0,12))

    progress = ttk.Progressbar(controls_frame, orient='horizontal', length=120, mode='determinate', maximum=100)
    progress.grid(row=0, column=9, padx=(0,12), sticky='ew')
    controls_frame.columnconfigure(9, weight=1)

    analyze_btn = ttk.Button(controls_frame, text='Analyze')
    analyze_btn.grid(row=0, column=10)
    # Make Analyze primary/default
    try:
        analyze_btn.configure(default='active')
    except Exception:
        pass
    # Press Enter triggers Analyze
    try:
        root.bind('<Return>', lambda _e: analyze_btn.invoke())
    except Exception:
        pass

    copy_btn = ttk.Button(controls_frame, text='Copy')
    save_btn = ttk.Button(controls_frame, text='Save')
    # Tracker controls (initially hidden; shown after first Analyze)
    tracker_interval_var = tk.StringVar(value='30')
    tracker_interval_label = ttk.Label(controls_frame, text='Track every (s):')
    tracker_interval_entry = ttk.Entry(controls_frame, textvariable=tracker_interval_var, width=6, justify='right')
    track_btn = ttk.Button(controls_frame, text='Track')
    # Initially hidden; will be shown after first Analyze
    buttons_shown = False

    # Simple instruction
    instruction_label = ttk.Label(main_frame, text='Press Analyze to fetch and rank coins.')
    instruction_label.grid(row=1, column=0, sticky='w', pady=(6, 6))

    # Table
    columns = ('rank','name','symbol','score','price','mcap','vol24h','pct24h','pct7d','link')
    tree = ttk.Treeview(main_frame, columns=columns, show='headings', height=12, selectmode='extended')
    headings = ['Rank','Name','Symbol','Score','Price','Market Cap','Vol 24h','% 24h','% 7d','Link']
    for cid, heading in zip(columns, headings):
        tree.heading(cid, text=heading)
        tree.column(
            cid,
            width=100 if cid not in ('name','price','mcap','vol24h','link') else 140 if cid=='link' else 120,
            anchor='w',
            stretch=False
        )
    tree.grid(row=2, column=0, sticky='nsew', pady=(10, 6))
    main_frame.rowconfigure(2, weight=1)

    # Log
    log_text = tk.Text(main_frame, height=8, state='disabled')
    log_text.grid(row=3, column=0, sticky='nsew')

    tip_text = filter_description(convert_var.get() or 'USD', apply_filter_var.get())
    tip_label = ttk.Label(main_frame, text=tip_text)
    tip_label.grid(row=4, column=0, sticky='w', pady=(6,0))
    tracker_status_var = tk.StringVar(value='')
    tracker_status_label = ttk.Label(main_frame, textvariable=tracker_status_var)
    tracker_status_label.grid(row=5, column=0, sticky='w', pady=(4,0))

    latest_rows: list = []
    latest_scores: List[CoinScore] = []

    # Tracking state
    tracking_active = False
    tracking_thread: Optional[threading.Thread] = None
    tracking_stop_event = threading.Event()
    tracking_start_ts: Optional[float] = None
    tracking_baseline_price_by_id: Dict[int, float] = {}
    tracking_price_history_by_id: Dict[int, List[Tuple[float, float]]] = {}
    TRACK_INTERVAL_SEC_DEFAULT = 30
    current_track_interval_sec = TRACK_INTERVAL_SEC_DEFAULT
    # Snapshot of analysis settings at tracking start (avoid reading Tk variables from worker thread)
    tracking_convert = 'USD'
    tracking_limit = 300
    tracking_apply_filter = True
    tracking_api_key = ""
    tracking_show_all = False
    tracking_tick_count = 0

    # Load persisted config
    cfg = load_config()
    if isinstance(cfg.get('use_api_key'), bool):
        use_key_var.set(bool(cfg.get('use_api_key')))
    if isinstance(cfg.get('api_key'), str) and cfg.get('api_key'):
        api_key_var.set(cfg.get('api_key'))
    else:
        # fallback to env only for display; do not persist automatically
        env_key = ensure_env_api_key()
        if env_key:
            api_key_var.set(env_key)

    # Handle show/hide of API key controls based on checkbox
    def refresh_api_key_controls():
        # Show/hide API key input + save button
        if use_key_var.get():
            api_key_entry.grid(row=0, column=5, padx=(0,12))
            save_key_btn.grid(row=0, column=6, padx=(0,12))
        else:
            api_key_entry.grid_remove()
            save_key_btn.grid_remove()

        # Show/hide tracker controls only when API key is enabled and after first Analyze
        try:
            if 'buttons_shown' in locals() or 'buttons_shown' in globals():
                pass
        except Exception:
            pass
        if 'buttons_shown' in locals() or 'buttons_shown' in globals():
            try:
                api_on = bool(use_key_var.get())
                if api_on and buttons_shown:
                    # Place tracker controls after Copy/Save
                    tracker_interval_label.grid(row=0, column=13, padx=(12,4))
                    tracker_interval_entry.grid(row=0, column=14, padx=(0,6))
                    track_btn.grid(row=0, column=15, padx=(0,0))
                else:
                    # Hide tracker controls and stop tracking if running
                    tracker_interval_label.grid_remove()
                    tracker_interval_entry.grid_remove()
                    track_btn.grid_remove()
                    if tracking_active:
                        try:
                            tracking_stop_event.set()
                            track_btn.configure(text='Track')
                        except Exception:
                            pass
            except Exception:
                pass
    refresh_api_key_controls()
    use_key_var.trace_add('write', lambda *_: refresh_api_key_controls())

    def append_log_line(msg: str) -> None:
        log(msg)
        try:
            log_text.configure(state='normal')
            log_text.insert('end', msg + '\n')
            log_text.see('end')
            log_text.configure(state='disabled')
        except Exception:
            pass

    def gui_progress(pct: int, msg: str) -> None:
        # Marshal updates onto main thread
        root.after(0, lambda: (progress.configure(value=pct), append_log_line(msg)))

    def update_table(table_values: list) -> None:
        # Ensure UI refresh by clearing and inserting, then update_idletasks
        try:
            tree.configure(displaycolumns=columns)  # Keep column order/layout stable
        except Exception:
            pass
        for item in tree.get_children():
            tree.delete(item)
        for row in table_values:
            # Ensure each row has all columns to avoid implicit column changes
            if len(row) < len(columns):
                row = list(row) + ["" for _ in range(len(columns) - len(row))]
            tree.insert('', 'end', values=row)
        tree.update_idletasks()

    def on_save_key():
        cfg = load_config()
        cfg['api_key'] = api_key_var.get().strip()
        cfg['use_api_key'] = bool(use_key_var.get())
        save_config(cfg)
        append_log_line('API key settings saved.')

    save_key_btn.configure(command=on_save_key)

    def get_selected_rows() -> list:
        sel_ids = tree.selection()
        if sel_ids:
            selected = [tree.item(i, 'values') for i in sel_ids]
            return [list(row) for row in selected]
        return latest_rows

    def on_copy_clicked():
        rows = get_selected_rows()
        if not rows:
            append_log_line('Nothing to copy.')
            return
        headings_row = ['Rank','Name','Symbol','Score','Price','Market Cap','Vol 24h','% 24h','% 7d']
        tsv_lines = ['\t'.join(headings_row)] + ['\t'.join(map(str, r)) for r in rows]
        text = '\n'.join(tsv_lines)
        try:
            root.clipboard_clear()
            root.clipboard_append(text)
            root.update()
            append_log_line(f'Copied {len(rows)} row(s) to clipboard.')
        except Exception as e:
            append_log_line(f'Copy failed: {e}')

    def on_save_clicked():
        rows = get_selected_rows()
        if not rows:
            append_log_line('Nothing to save.')
            return
        path = filedialog.asksaveasfilename(
            title='Save results',
            defaultextension='.csv',
            filetypes=[('CSV', '*.csv'), ('TSV', '*.tsv'), ('JSON', '*.json')]
        )
        if not path:
            return
        headings_row = ['Rank','Name','Symbol','Score','Price','Market Cap','Vol 24h','% 24h','% 7d']
        try:
            if path.lower().endswith('.json'):
                keys = ['rank','name','symbol','score','price','market_cap','vol24h','pct24h','pct7d']
                data = [dict(zip(keys, r)) for r in rows]
                with open(path, 'w', encoding='utf-8') as f:
                    json.dump(data, f, indent=2)
            elif path.lower().endswith('.tsv'):
                with open(path, 'w', encoding='utf-8', newline='') as f:
                    writer = csv.writer(f, delimiter='\t')
                    writer.writerow(headings_row)
                    writer.writerows(rows)
            else:
                with open(path, 'w', encoding='utf-8', newline='') as f:
                    writer = csv.writer(f)
                    writer.writerow(headings_row)
                    writer.writerows(rows)
            append_log_line(f'Saved {len(rows)} row(s) to {path}.')
        except Exception as e:
            append_log_line(f'Save failed: {e}')

    copy_btn.configure(command=on_copy_clicked)
    save_btn.configure(command=on_save_clicked)

    def coin_link(coin: CoinScore) -> str:
        # Prefer slug if available; fallback to symbol lowercased
        if coin.slug:
            return f"https://coinmarketcap.com/currencies/{coin.slug}/"
        return f"https://coinmarketcap.com/currencies/{coin.name.lower().replace(' ', '-')}/"

    def build_table_values(rows: List[CoinScore], convert_code: str) -> list:
        values = []
        for idx, c in enumerate(rows, start=1):
            values.append([
                idx,
                c.name,
                c.symbol,
                f"{c.score:.2f}",
                format_currency(c.price, convert_code),
                format_currency(c.market_cap, convert_code),
                format_currency(c.volume_24h, convert_code),
                f"{c.percent_change_24h:.2f}%",
                f"{c.percent_change_7d:.2f}%",
                coin_link(c),
            ])
        return values

    def refresh_table_for_toggle():
        if not latest_scores:
            return
        convert_code = convert_var.get() or 'USD'
        rows = latest_scores if show_all_var.get() else latest_scores[:10]
        table_values = build_table_values(rows, convert_code)
        nonlocal latest_rows
        latest_rows = table_values
        update_table(table_values)
        # Update tip to reflect filter switch
        try:
            tip_label.configure(text=filter_description(convert_code, apply_filter_var.get()))
        except Exception:
            pass

    def on_analyze_clicked():
        append_log_line('Analyze button clicked.')
        def run_in_thread():
            nonlocal latest_rows
            nonlocal latest_scores
            nonlocal buttons_shown
            try:
                limit = int(limit_var.get())
            except ValueError:
                limit = 300
            convert = convert_var.get() or 'USD'
            # Prepare API key according to toggle
            effective_key = api_key_var.get().strip() if use_key_var.get() and api_key_var.get().strip() else ""
            if use_key_var.get() and not effective_key:
                append_log_line('Use API key is ON but no key provided; proceeding with public endpoint.')
            try:
                scores = run_analysis(limit=limit, convert=convert, progress_cb=gui_progress, api_key=effective_key, apply_filter=apply_filter_var.get())
            except Exception as e:
                gui_progress(0, f'Failed: {e}')
                return

            # Save scores and decide displayed subset
            latest_scores = scores
            rows = scores if show_all_var.get() else scores[:10]
            table_values = build_table_values(rows, convert)
            latest_rows = table_values
            # Also print results to console for CLI users
            try:
                print("\nTop 10 Coins:")
                for idx, c in enumerate(scores[:10], start=1):
                    print(f"{idx:2d}. {c.name} ({c.symbol}) | Score {c.score:.2f} | Price {format_currency(c.price, convert)} | Mcap {format_currency(c.market_cap, convert)} | Vol {format_currency(c.volume_24h, convert)} | 24h {c.percent_change_24h:.2f}% | 7d {c.percent_change_7d:.2f}%")
            except Exception:
                pass
            def finalize_ui():
                update_table(table_values)
                progress.configure(value=100)
                # Update tip label with current filter explanation
                try:
                    tip_label.configure(text=filter_description(convert, apply_filter_var.get()))
                except Exception:
                    pass
                # Show Copy/Save/Track controls after first successful run
                nonlocal buttons_shown
                if not buttons_shown:
                    # Order: Analyze | Copy | Save | (Tracker controls only if API ON)
                    copy_btn.grid(row=0, column=11, padx=(12,0))
                    save_btn.grid(row=0, column=12, padx=(6,0))
                    buttons_shown = True
                    # Defer tracker controls placement to API key refresh handler
                    refresh_api_key_controls()
                append_log_line('Results updated.')
            root.after(0, finalize_ui)

        threading.Thread(target=run_in_thread, daemon=True).start()

    analyze_btn.configure(command=on_analyze_clicked)

    # Re-render table when Show all is toggled
    show_all_var.trace_add('write', lambda *_: refresh_table_for_toggle())
    apply_filter_var.trace_add('write', lambda *_: refresh_table_for_toggle())

    def on_tree_double_click(_event=None):
        # Open link column on double-click
        sel = tree.selection()
        if not sel:
            return
        item_id = sel[0]
        values = tree.item(item_id, 'values')
        if not values or len(values) < 10:
            return
        url = values[9]
        try:
            import webbrowser
            webbrowser.open(url)
            append_log_line(f'Opening {url}')
        except Exception as e:
            append_log_line(f'Failed to open link: {e}')

    tree.bind('<Double-1>', on_tree_double_click)

    # ---------------
    # Tracking logic
    # ---------------

    def update_tracker_status(text: str) -> None:
        try:
            tracker_status_var.set(text)
            tracker_status_label.update_idletasks()
        except Exception:
            pass

    def parse_interval_input(raw_text: str) -> int:
        # Accept integers, and be forgiving (e.g., "10s") by extracting first number
        text = (raw_text or '').strip()
        if not text:
            return TRACK_INTERVAL_SEC_DEFAULT
        try:
            value = int(float(text))
        except Exception:
            match = re.search(r"\d+(?:\.\d+)?", text)
            if match:
                try:
                    value = int(float(match.group(0)))
                except Exception:
                    value = TRACK_INTERVAL_SEC_DEFAULT
            else:
                value = TRACK_INTERVAL_SEC_DEFAULT
        return max(1, min(3600, value))

    def compute_projection_pct(history: List[Tuple[float, float]], horizon_seconds: int = 300) -> Optional[float]:
        # Use linear regression on log-price to estimate short-term growth rate
        if len(history) < 3:
            return None
        try:
            times = np.array([t for t, _ in history], dtype=float)
            prices = np.array([p for _, p in history], dtype=float)
            # Normalize time to start at 0 to improve conditioning
            t0 = times[0]
            times = times - t0
            logp = np.log(np.clip(prices, 1e-12, None))
            slope, intercept = np.polyfit(times, logp, 1)
            future_logp = intercept + slope * (times[-1] + horizon_seconds)
            proj_pct = np.exp(future_logp - logp[-1]) - 1.0
            return float(proj_pct * 100.0)
        except Exception:
            return None

    def fetch_cmc_public_quotes_multi(
        ids: List[int],
        symbol_to_id: Dict[str, int],
        slug_to_id: Dict[str, int],
        convert: str,
    ) -> Dict[int, float]:
        # Tries multiple public CMC data-api endpoints and query styles to retrieve fresh quotes
        headers = {
            'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/117.0 Safari/537.36',
            'Cache-Control': 'no-cache, no-store, must-revalidate',
            'Pragma': 'no-cache',
            'Accept': 'application/json, text/plain, */*',
            'Origin': 'https://coinmarketcap.com',
            'Referer': 'https://coinmarketcap.com/',
        }
        def try_request(params: Dict[str, str]) -> Dict[int, float]:
            candidate_urls = [
                'https://api.coinmarketcap.com/data-api/v3/cryptocurrency/quotes/latest',
                'https://api.coinmarketcap.com/data-api/v3/cryptocurrency/quote/latest',
            ]
            for url in candidate_urls:
                try:
                    param_payload = dict(params)
                    param_payload['_ts'] = str(int(time.time()))
                    param_payload['_r'] = str(random.randint(0, 1_000_000))
                    resp = requests.get(url, headers=headers, params=param_payload, timeout=12)
                    if resp.status_code != 200:
                        continue
                    payload = resp.json()
                    data = payload.get('data')
                    result: Dict[int, float] = {}
                    if isinstance(data, dict):
                        # data may be dict keyed by id strings or symbol strings
                        for key, val in data.items():
                            # Derive id from response
                            cid = None
                            if isinstance(val, dict) and 'id' in val:
                                try:
                                    cid = int(val.get('id'))
                                except Exception:
                                    cid = None
                            if cid is None:
                                # map by key via symbol or slug maps
                                if key in symbol_to_id:
                                    cid = symbol_to_id[key]
                                elif key in slug_to_id:
                                    cid = slug_to_id[key]
                                else:
                                    try:
                                        cid = int(key)
                                    except Exception:
                                        cid = None
                            if cid is None:
                                continue
                            q = (val.get('quote') or {}).get(convert.upper(), {}) if isinstance(val, dict) else {}
                            price_val = q.get('price')
                            if isinstance(price_val, (int, float)):
                                result[cid] = float(price_val)
                    elif isinstance(data, list):
                        for val in data:
                            if not isinstance(val, dict):
                                continue
                            try:
                                cid = int(val.get('id'))
                            except Exception:
                                continue
                            q = (val.get('quote') or {}).get(convert.upper(), {})
                            price_val = q.get('price')
                            if isinstance(price_val, (int, float)):
                                result[cid] = float(price_val)
                    if result:
                        return result
                except Exception:
                    continue
            return {}

        # Attempt id-based query first
        result = {}
        if ids:
            result = try_request({'id': ','.join(str(i) for i in ids), 'convert': convert})
        if result:
            return result
        # Fall back to symbol-based query
        if symbol_to_id:
            result = try_request({'symbol': ','.join(symbol_to_id.keys()), 'convert': convert})
        if result:
            return result
        # Fall back to slug-based query
        if slug_to_id:
            result = try_request({'slug': ','.join(slug_to_id.keys()), 'convert': convert})
        return result

    def tracking_loop():
        nonlocal tracking_active
        nonlocal tracking_start_ts
        nonlocal latest_scores
        nonlocal latest_rows
        nonlocal current_track_interval_sec
        nonlocal tracking_tick_count
        # Schedule UI updates on main thread
        try:
            root.after(0, lambda: update_tracker_status(f"Tracking active (every {current_track_interval_sec}s)..."))
            root.after(0, lambda: append_log_line('Tracker started.'))
        except Exception:
            pass
        while not tracking_stop_event.is_set():
            loop_started = time.time()
            try:
                # Re-run analysis to refresh table and values
                scores = run_analysis(
                    limit=int(tracking_limit),
                    convert=tracking_convert,
                    progress_cb=None,
                    api_key=tracking_api_key,
                    apply_filter=tracking_apply_filter
                )
            except Exception as e:
                root.after(0, lambda: append_log_line(f'Tracker fetch failed: {e}'))
                time.sleep(current_track_interval_sec)
                continue

            # Initialize tracking start timestamp on first successful cycle
            if tracking_start_ts is None:
                tracking_start_ts = loop_started

            # Determine which coins are currently displayed (respect Show all toggle at start)
            display_rows = scores if tracking_show_all else scores[:10]

            # Try to get fresher prices: prefer CMC PRO quotes if key is present; otherwise try CMC public quotes endpoints (ids/symbols/slugs)
            fresh_price_by_id: Dict[int, float] = {}
            ids_list = [int(c.id) for c in display_rows if isinstance(c.id, (int,))]
            if tracking_api_key and ids_list:
                try:
                    headers = {'X-CMC_PRO_API_KEY': tracking_api_key}
                    params = {
                        'id': ','.join(str(i) for i in ids_list),
                        'convert': tracking_convert,
                    }
                    resp = requests.get(
                        'https://pro-api.coinmarketcap.com/v2/cryptocurrency/quotes/latest',
                        headers=headers,
                        params=params,
                        timeout=12,
                    )
                    if resp.status_code == 200:
                        payload = resp.json()
                        data = payload.get('data') or {}
                        for key, val in data.items():
                            try:
                                cid = int(val.get('id') or int(key))
                            except Exception:
                                continue
                            q = (val.get('quote') or {}).get(tracking_convert.upper(), {})
                            price_val = q.get('price')
                            if isinstance(price_val, (int, float)):
                                fresh_price_by_id[cid] = float(price_val)
                    else:
                        root.after(0, lambda: append_log_line(f'PRO quotes/latest failed: {resp.status_code}'))
                except Exception as e:
                    root.after(0, lambda: append_log_line(f'PRO quotes/latest error: {e}'))
            if not fresh_price_by_id:
                sym_to_id = {str(c.symbol).upper(): int(c.id) for c in display_rows if c.symbol}
                slug_to_id = {str(c.slug).lower(): int(c.id) for c in display_rows if c.slug}
                fresh_price_by_id = fetch_cmc_public_quotes_multi(ids_list, sym_to_id, slug_to_id, tracking_convert)

            # Update baselines and histories
            now_ts = loop_started
            for c in display_rows:
                try:
                    cid = int(c.id)
                except Exception:
                    continue
                # Prefer fresher quote if available; otherwise use analysis snapshot
                price_now = float(fresh_price_by_id.get(cid, c.price))
                # Reflect in-table price for visibility
                try:
                    c.price = price_now
                except Exception:
                    pass
                if cid not in tracking_baseline_price_by_id:
                    tracking_baseline_price_by_id[cid] = price_now
                tracking_price_history_by_id.setdefault(cid, []).append((now_ts, price_now))
                # Keep only last 200 points to bound memory
                if len(tracking_price_history_by_id[cid]) > 200:
                    tracking_price_history_by_id[cid] = tracking_price_history_by_id[cid][-200:]

            # Compute stats for displayed set
            changes = []  # percent since start
            last_changes = []  # percent since previous sample
            delta_prices = []  # price delta since start (in quote currency units)
            best = None  # (pct, name, symbol)
            worst = None
            projections = []
            for c in display_rows:
                cid = int(c.id)
                base = tracking_baseline_price_by_id.get(cid)
                if base and base > 0:
                    pct = (float(c.price) / base - 1.0) * 100.0
                    changes.append(pct)
                    delta_prices.append(float(c.price) - base)
                    if best is None or pct > best[0]:
                        best = (pct, c.name, c.symbol)
                    if worst is None or pct < worst[0]:
                        worst = (pct, c.name, c.symbol)
                hist = tracking_price_history_by_id.get(cid, [])
                proj = compute_projection_pct(hist)
                if proj is not None:
                    projections.append(proj)
                if hist and len(hist) >= 2:
                    prev_price = float(hist[-2][1])
                    if prev_price > 0:
                        last_changes.append((float(c.price) / prev_price - 1.0) * 100.0)

            avg_change = (sum(changes) / len(changes)) if changes else 0.0
            avg_proj = (sum(projections) / len(projections)) if projections else None
            avg_last_change = (sum(last_changes) / len(last_changes)) if last_changes else 0.0
            avg_delta_price = (sum(delta_prices) / len(delta_prices)) if delta_prices else 0.0

            # Build and update table values similar to Analyze
            convert_code = tracking_convert
            rows = display_rows
            table_values = build_table_values(rows, convert_code)
            latest_scores = scores
            latest_rows = table_values

            tracking_tick_count += 1
            tick_ts = time.strftime('%H:%M:%S')

            def finalize_cycle():
                # Stabilize columns each tick before updating rows
                try:
                    tree.configure(displaycolumns=columns)
                except Exception:
                    pass
                update_table(table_values)
                status = (
                    f"Tracking {len(rows)} coin(s). Tick #{tracking_tick_count} @ {tick_ts}. "
                    f"Avg Δ since start: {avg_change:+.6f}% "
                    f"(Δpx avg: {format_currency(avg_delta_price, tracking_convert)})"
                )
                if best:
                    status += f" | Best: {best[1]} ({best[2]}) {best[0]:+.6f}%"
                if worst:
                    status += f" | Worst: {worst[1]} ({worst[2]}) {worst[0]:+.6f}%"
                status += f" | Δ last avg: {avg_last_change:+.8f}%"
                if avg_proj is not None:
                    status += f" | Next 5m proj (avg): {avg_proj:+.6f}%"
                update_tracker_status(status)
                # Force paint; also nudge the event loop to process pending draws
                try:
                    root.update_idletasks()
                    root.after_idle(lambda: None)
                except Exception:
                    pass
            try:
                root.after(0, finalize_cycle)
            except Exception:
                # As a fallback, call directly (still on worker thread; may be ignored by Tk)
                finalize_cycle()

            # Sleep remaining interval time
            elapsed = time.time() - loop_started
            sleep_seconds = max(1.0, current_track_interval_sec - elapsed)
            # Break sleep into small chunks to be responsive to stop and apply interval changes quickly
            slept = 0.0
            while slept < sleep_seconds and not tracking_stop_event.is_set():
                # Check if user changed the interval mid-sleep; if so, apply immediately next cycle
                new_interval = parse_interval_input(tracker_interval_var.get())
                if new_interval != current_track_interval_sec:
                    current_track_interval_sec = new_interval
                    break
                step = min(0.2, sleep_seconds - slept)
                time.sleep(step)
                slept += step

        # Cleanup on stop
        root.after(0, lambda: update_tracker_status('Tracking stopped.'))
        tracking_active = False
        tracking_tick_count = 0

    def on_track_clicked():
        nonlocal tracking_active
        nonlocal tracking_thread
        nonlocal current_track_interval_sec
        nonlocal tracking_convert
        nonlocal tracking_limit
        nonlocal tracking_apply_filter
        nonlocal tracking_api_key
        nonlocal tracking_show_all
        if not tracking_active:
            # Start tracking
            tracking_stop_event.clear()
            # Reset baseline/histories for a fresh session
            tracking_baseline_price_by_id.clear()
            tracking_price_history_by_id.clear()
            nonlocal tracking_start_ts
            tracking_start_ts = None
            # Snapshot UI settings safely on main thread
            interval_val = parse_interval_input(tracker_interval_var.get())
            current_track_interval_sec = interval_val
            try:
                tracking_limit = int(limit_var.get().strip() or '300')
            except Exception:
                tracking_limit = 300
            tracking_convert = convert_var.get() or 'USD'
            tracking_apply_filter = bool(apply_filter_var.get())
            # Prepare API key according to toggle
            if bool(use_key_var.get()) and (api_key_var.get() or '').strip():
                tracking_api_key = (api_key_var.get() or '').strip()
            else:
                tracking_api_key = ""
            tracking_show_all = bool(show_all_var.get())
            # Establish baseline immediately from current displayed results so first tick has a delta
            try:
                baseline_now = time.time()
                baseline_rows = latest_scores if tracking_show_all else latest_scores[:10]
                for c in baseline_rows:
                    try:
                        cid = int(c.id)
                        price0 = float(c.price)
                    except Exception:
                        continue
                    tracking_baseline_price_by_id[cid] = price0
                    tracking_price_history_by_id[cid] = [(baseline_now, price0)]
                tracking_start_ts = baseline_now
            except Exception:
                pass
            try:
                track_btn.configure(text='Stop')
            except Exception:
                pass
            tracking_active = True
            tracking_thread = threading.Thread(target=tracking_loop, daemon=True)
            tracking_thread.start()
        else:
            # Stop tracking
            tracking_stop_event.set()
            try:
                track_btn.configure(text='Track')
            except Exception:
                pass
            append_log_line('Stopping tracker...')

    track_btn.configure(command=on_track_clicked)

    root.minsize(900, 500)
    root.mainloop()


# -----------------------------
# Headless fallback (CLI only)
# -----------------------------


def run_cli():
    limit = int(os.getenv('LIMIT', '300'))
    convert = os.getenv('CONVERT', 'USD')
    cfg = load_config()
    cfg_exists = os.path.exists(get_config_path())
    use_key = bool(cfg.get('use_api_key')) if cfg_exists else None
    if cfg_exists:
        # Respect explicit ON/OFF from config; do not fallback to env when OFF
        key = (cfg.get('api_key') or '').strip() if use_key else ""
    else:
        # No config yet; allow env var usage
        key = (ensure_env_api_key() or '').strip()
    def cli_progress(p: int, m: str) -> None:
        # Log to console with percent for CLI mode
        print(f"[{p:3d}%] {m}")
    scores = run_analysis(limit=limit, convert=convert, progress_cb=cli_progress, api_key=(key or ""))
    print("\n" + filter_description(convert))
    print("\nTop 10 Coins:")
    for idx, c in enumerate(scores[:10], start=1):
        print(f"{idx:2d}. {c.name} ({c.symbol}) | Score {c.score:.2f} | Price {format_currency(c.price, convert)} | Mcap {format_currency(c.market_cap, convert)} | Vol {format_currency(c.volume_24h, convert)} | 24h {c.percent_change_24h:.2f}% | 7d {c.percent_change_7d:.2f}%")


if __name__ == '__main__':
    try:
        # Try GUI
        build_gui()
    except Exception as e:
        log(f"GUI failed to start ({e}). Running in CLI mode...")
        run_cli()
