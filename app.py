import os
import sys
import time
import json
import threading
from dataclasses import dataclass
from typing import List, Dict, Any, Optional, Tuple

import requests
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
    }
    headers = {
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/117.0 Safari/537.36'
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
        tree.column(cid, width=100 if cid not in ('name','price','mcap','vol24h','link') else 140 if cid=='link' else 120, anchor='w')
    tree.grid(row=2, column=0, sticky='nsew', pady=(10, 6))
    main_frame.rowconfigure(2, weight=1)

    # Log
    log_text = tk.Text(main_frame, height=8, state='disabled')
    log_text.grid(row=3, column=0, sticky='nsew')

    tip_text = filter_description(convert_var.get() or 'USD', apply_filter_var.get())
    tip_label = ttk.Label(main_frame, text=tip_text)
    tip_label.grid(row=4, column=0, sticky='w', pady=(6,0))

    latest_rows: list = []
    latest_scores: List[CoinScore] = []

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
        if use_key_var.get():
            api_key_entry.grid(row=0, column=5, padx=(0,12))
            save_key_btn.grid(row=0, column=6, padx=(0,12))
        else:
            api_key_entry.grid_remove()
            save_key_btn.grid_remove()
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
        for item in tree.get_children():
            tree.delete(item)
        for row in table_values:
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
                # Show Copy/Save buttons after first successful run
                nonlocal buttons_shown
                if not buttons_shown:
                    # Space between Analyze and Copy; no space between Copy and Save
                    copy_btn.grid(row=0, column=11, padx=(12,0))
                    save_btn.grid(row=0, column=12, padx=(0,0))
                    buttons_shown = True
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
