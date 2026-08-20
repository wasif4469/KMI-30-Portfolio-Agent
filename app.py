import streamlit as st
import pandas as pd
import pdfplumber
import math
import os
import re
import io
import requests
import certifi
from bs4 import BeautifulSoup
from tabulate import tabulate

# --- PAGE CONFIGURATION ---
st.set_page_config(
    page_title="KMI-30 Portfolio Agent",
    page_icon="📈",
    layout="wide"
)

# --- STYLING ---
st.markdown("""
    <style>
    .main {
        background-color: #f5f7f9;
    }
    .stButton>button {
        width: 100%;
        border-radius: 5px;
        height: 3em;
        background-color: #004b87;
        color: white;
    }
    .stDownloadButton>button {
        width: 100%;
        border-radius: 5px;
        background-color: #28a745;
        color: white;
    }
    </style>
    """, unsafe_allow_html=True)

# --- CORE LOGIC ---

def clean_numeric(val):
    if val is None or val == "":
        return 0.0
    if not isinstance(val, str):
        try:
            return float(val)
        except:
            return 0.0
    v = val.replace('%', '').replace(',', '').replace('$', '').strip()
    try:
        return float(v)
    except ValueError:
        return 0.0

def find_column(df, keywords):
    for col in df.columns:
        col_lower = str(col).lower()
        if any(k in col_lower for k in keywords):
            return col
    return None

def _find_col(header_names, *keywords, default=None):
    """Return the index of the first header containing any keyword."""
    for i, name in enumerate(header_names):
        if any(k in name for k in keywords):
            return i
    return default

def _cell_value(cell):
    """Prefer the machine-readable data-order attribute, else visible text."""
    if cell is None:
        return ""
    return (cell.get("data-order") or cell.get_text(strip=True) or "").strip()

def parse_psx_table(table):
    """Parse a PSX ``table.tbl`` element into a Symbol/Price/Market Cap DataFrame.

    Columns are located by header name (robust to layout changes) and values
    are read from the machine-readable ``data-order`` attribute when present.
    This is the single source of truth for PSX table parsing, shared by the
    live-fetch flow and the HTML-upload flow so both behave identically.
    """
    header_names = [th.get_text(strip=True).lower() for th in table.find("thead").find_all("th")]

    sym_idx = _find_col(header_names, "symbol", default=0)
    price_idx = _find_col(header_names, "current", "price", default=None)
    if price_idx is None:
        price_idx = _find_col(header_names, "ldcp", default=3)
    cap_idx = _find_col(header_names, "market cap", default=10)

    rows = table.find("tbody").find_all("tr")
    data = []
    for row in rows:
        cols = row.find_all("td")
        if len(cols) <= max(sym_idx, price_idx, cap_idx):
            continue
        symbol = _cell_value(cols[sym_idx])
        price = _cell_value(cols[price_idx])
        m_cap = _cell_value(cols[cap_idx])
        if not symbol:
            continue
        data.append({"Symbol": symbol, "Price": price, "Market Cap (M)": m_cap})
    return pd.DataFrame(data)

def _rows_from_pdf_table(table):
    """Map a pdfplumber-extracted table to Symbol/Price/Market Cap rows.

    Uses the same header-name-driven column mapping as the live PSX flow.
    Returns [] when the table has no recognisable PSX header.
    """
    rows = [[(c or "").strip() for c in r] for r in (table or []) if r]
    if not rows:
        return []

    hdr_i = None
    for i, r in enumerate(rows[:6]):
        if "symbol" in " ".join(r).lower():
            hdr_i = i
            break
    if hdr_i is None:
        return []

    header_names = [c.lower() for c in rows[hdr_i]]
    sym_idx = _find_col(header_names, "symbol", default=None)
    price_idx = _find_col(header_names, "current", "price", default=None)
    if price_idx is None:
        price_idx = _find_col(header_names, "ldcp", default=None)
    cap_idx = _find_col(header_names, "market cap", default=None)
    if sym_idx is None or price_idx is None or cap_idx is None:
        return []

    out = []
    for r in rows[hdr_i + 1:]:
        if len(r) <= max(sym_idx, price_idx, cap_idx):
            continue
        symbol = r[sym_idx].strip()
        if not symbol or not re.match(r'^[A-Z0-9.\-]+$', symbol.upper()):
            continue
        out.append({
            "Symbol": symbol.upper(),
            "Price": r[price_idx].strip(),
            "Market Cap (M)": r[cap_idx].strip(),
        })
    return out

_NUM_TOKEN_RE = re.compile(r'^-?[\d,]+(?:\.\d+)?%?$')
_TICKER_RE = re.compile(r'^[A-Z][A-Z0-9.\-]{2,15}$')
# Ex-dividend/bonus markers and header fragments that look like tickers.
_NON_TICKERS = {"XD", "XB", "XR", "BC", "IDX", "KMI", "SYMBOL", "NAME", "LDCP",
                "CURRENT", "CHANGE", "VOLUME", "MARKET", "CAP", "POINT", "WTG",
                "FREEFLOAT", "TOTAL"}

def _rows_from_text_lines(lines):
    """Parse PSX rows from the text of a browser 'print to PDF' export.

    In that export the header wraps across several lines and long company
    names wrap too, sometimes pushing the ticker onto its own line. So rather
    than relying on column geometry, each data row is recognised by its
    trailing run of 9 numeric fields:

        LDCP CURRENT CHANGE CHANGE(%) IDX_WTG(%) IDX_POINT VOLUME FREEFLOAT MARKET_CAP

    CURRENT (the price) is the 2nd of those and MARKET CAP the last, counted
    from the end so extra numbers inside a company name cannot shift them.
    """
    out = []
    pending_symbol = None
    for raw in lines:
        line = (raw or "").strip()
        if not line:
            continue
        toks = line.split()
        nums = [t for t in toks if _NUM_TOKEN_RE.match(t)]

        if len(nums) >= 9:
            # Match on the raw token: real tickers are already upper-case in the
            # PDF, while wrapped company names are Title Case ("Engro ...").
            first = toks[0].strip(",")
            if _TICKER_RE.match(first) and first not in _NON_TICKERS:
                symbol = first
            else:
                symbol = pending_symbol
            if not symbol:
                continue
            tail = nums[-9:]
            out.append({
                "Symbol": symbol,
                "Price": tail[1],           # CURRENT
                "Market Cap (M)": tail[8],  # MARKET CAP (M)
            })
            pending_symbol = None
        elif len(toks) == 1:
            candidate = toks[0].strip(",")
            if _TICKER_RE.match(candidate) and candidate not in _NON_TICKERS:
                pending_symbol = candidate
    return out

def extract_from_pdf(file_bytes):
    """Extract Symbol/Price/Market Cap rows from a PSX PDF snapshot.

    Strategy 1: pdfplumber table extraction with header-name column mapping —
    the same logic as the live PSX flow. Works for PDFs with real ruled tables.
    Strategy 2: text parsing keyed on each row's trailing 9 numeric fields,
    which handles browser 'print to PDF' exports where the header and the
    company names wrap across multiple lines.
    """
    all_data = []
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            # --- Strategy 1: real table extraction, mapped by header name ---
            for page in pdf.pages:
                for table in (page.extract_tables() or []):
                    all_data.extend(_rows_from_pdf_table(table))
            if all_data:
                return pd.DataFrame(all_data)

            # --- Strategy 2: text parsing for 'print to PDF' exports ---
            for page in pdf.pages:
                text = page.extract_text() or ""
                all_data.extend(_rows_from_text_lines(text.split("\n")))
    except Exception as e:
        st.error(f"Error reading PDF: {e}")
        return None
    return pd.DataFrame(all_data)

def extract_from_html(file_content):
    """Extract Symbol/Price/Market Cap rows from an uploaded HTML snapshot.

    Uses the exact same header-driven, data-order-aware parser as the live
    PSX fetch (``parse_psx_table``) when the uploaded file is a saved copy of
    a ``table.tbl`` PSX page. Falls back to generic table detection for any
    other HTML snapshot shape.
    """
    try:
        soup = BeautifulSoup(file_content, "html.parser")
        table = soup.find("table", {"class": "tbl"})
        if table and table.find("thead") and table.find("tbody"):
            df = parse_psx_table(table)
            if not df.empty:
                return df

        # Fallback: generic table detection for non-PSX-shaped HTML.
        dfs = pd.read_html(io.BytesIO(file_content))
        if not dfs:
            return None
        best_df, best_score, keywords = None, -1, ['market cap', 'capitalization', 'price', 'symbol']
        for df in dfs:
            score = sum(2 for k in keywords if k in " ".join([str(c).lower() for c in df.columns]))
            if score > best_score:
                best_score, best_df = score, df
        if best_df is not None:
            if isinstance(best_df.columns, pd.MultiIndex):
                best_df.columns = ['_'.join(col).strip() for col in best_df.columns.values]
            return best_df
        return max(dfs, key=len)
    except Exception as e:
        st.error(f"Error reading HTML: {e}")
        return None

def fetch_live_psx_data():
    """Fetch live KMI‑30 data from the PSX website using urllib.

    This version mimics a real browser via a custom User‑Agent header and
    implements a simple retry loop (up to 5 attempts). It returns a pandas
    ``DataFrame`` with columns ``Symbol``, ``Price`` and ``Market Cap (M)`` or
    ``None`` on failure.
    """
    import urllib.request
    import urllib.error
    import time

    url = "https://dps.psx.com.pk/indices/KMI30"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/91.0.4472.124 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.5",
        "Connection": "keep-alive",
    }

    for attempt in range(1, 6):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as resp:
                html = resp.read().decode("utf-8", errors="ignore")
            soup = BeautifulSoup(html, "html.parser")
            table = soup.find("table", {"class": "tbl"})
            if not table:
                st.error("Could not locate the data table on the page.")
                return None

            df = parse_psx_table(table)
            if df.empty:
                st.error("The PSX data table was found but contained no rows.")
                return None
            return df
        except (urllib.error.URLError, urllib.error.HTTPError, ConnectionResetError) as e:
            st.error(f"Attempt {attempt} of 5 failed: {e}")
            if attempt < 5:
                time.sleep(2 * attempt)
            else:
                st.error(
                    "Failed to fetch live PSX data after multiple attempts. "
                    "Please check your internet connection or try again later."
                )
                return None
        except Exception as e:
            st.error(f"Unexpected error while fetching live data: {e}")
            return None
    return None

# --- UI APP ---

def main():
    st.title("📈 KMI-30 Portfolio Investment Agent")
    st.markdown("Optimize your Shariah-compliant portfolio based on Market Capitalization (Live or Uploaded).")
    
    with st.sidebar:
        st.header("1. Input Configuration")
        data_source = st.radio("Select Data Source", ["Upload File (PDF/HTML)", "Live PSX Data (Scrape)"])
        st.divider()
        st.header("2. Portfolio Settings")
        investment = st.number_input("Investment Amount (PKR)", min_value=1.0, value=30000.0, step=1000.0, format="%.2f")
        top_n = st.selectbox("Number of Top Companies", [5, 10, 15, 20, 30], index=3)
        
    df = None
    if data_source == "Upload File (PDF/HTML)":
        uploaded_file = st.file_uploader("Upload KMI-30 Snapshot", type=['pdf', 'html', 'htm'])
        if uploaded_file:
            file_bytes = uploaded_file.read()
            # Dispatch on the file extension: the browser-reported MIME type is
            # unreliable (often empty or octet-stream) and would send a PDF into
            # the HTML parser.
            is_pdf = uploaded_file.name.lower().endswith(".pdf")
            with st.spinner("Extracting from file..."):
                df = extract_from_pdf(file_bytes) if is_pdf else extract_from_html(file_bytes)

            if df is None or df.empty:
                st.error(
                    f"Could not extract any rows from **{uploaded_file.name}**. "
                    "The file was read, but no PSX data table was recognised inside it."
                )
                with st.expander("Debug: what the parser saw"):
                    st.write(f"File type detected: {'PDF' if is_pdf else 'HTML'}")
                    st.write(f"Size: {len(file_bytes):,} bytes")
                    if is_pdf:
                        try:
                            with pdfplumber.open(io.BytesIO(file_bytes)) as _pdf:
                                st.write(f"Pages: {len(_pdf.pages)}")
                                st.text((_pdf.pages[0].extract_text() or "")[:1500])
                        except Exception as _e:
                            st.write(f"Could not read PDF: {_e}")
                    else:
                        st.text(file_bytes[:1500].decode("utf-8", errors="ignore"))
    else:
        if st.button("Fetch Latest Data from PSX Portal"):
            with st.spinner("Scraping live data from PSX..."):
                try:
                    df = fetch_live_psx_data()
                except Exception as e:
                    st.error(f"Failed to fetch data: {e}")
                    df = None

    if df is not None and not df.empty:
        symbol_col = find_column(df, ['symbol', 'ticker', 'company', 'name'])
        cap_col = find_column(df, ['market', 'cap', 'capitalization', 'freefloat'])
        price_col = find_column(df, ['price', 'current', 'last', 'val'])

        if not all([symbol_col, cap_col, price_col]):
            st.error(f"Missing columns. Found: {list(df.columns)}")
            return

        df[cap_col] = df[cap_col].apply(clean_numeric)
        df[price_col] = df[price_col].apply(clean_numeric)
        
        df_top = df[df[cap_col] > 0].sort_values(by=cap_col, ascending=False).head(top_n).copy()
        
        total_market_cap = df_top[cap_col].sum()
        df_top['Weight'] = df_top[cap_col] / total_market_cap
        
        # --- INITIAL ALLOCATION (FLOOR) ---
        target_data = []
        total_actual = 0.0
        for _, row in df_top.iterrows():
            target_amount = investment * row['Weight']
            price = row[price_col]
            
            # Initial shares (floor)
            initial_shares = math.floor(target_amount / price) if price > 0 else 0
            invested = initial_shares * price
            total_actual += invested
            
            # Track the 'remainder' (how much of a share was cut off) to prioritize re-investment
            remainder = (target_amount / price) - initial_shares if price > 0 else 0
            
            target_data.append({
                "Symbol": row[symbol_col],
                "Market Cap (M)": row[cap_col],
                "Allocation (%)": row['Weight'] * 100,
                "Price (PKR)": price,
                "Shares": initial_shares,
                "Invested (PKR)": invested,
                "remainder": remainder
            })
        
        # --- CASH OPTIMIZATION (SWEEP) ---
        remaining = investment - total_actual
        # Sort by remainder descending to give extra shares to those closest to the next one
        target_data.sort(key=lambda x: x['remainder'], reverse=True)
        
        # Keep buying 1 share at a time for companies in priority order as long as cash allows
        # Limit to a few passes to ensure we don't skew the index weight too much
        for _ in range(5): # Up to 5 rounds of adjustments
            if remaining < min((d['Price (PKR)'] for d in target_data if d['Price (PKR)'] > 0), default=float('inf')):
                break
                
            for item in target_data:
                p = item['Price (PKR)']
                if p > 0 and remaining >= p:
                    item['Shares'] += 1
                    item['Invested (PKR)'] += p
                    remaining -= p
                    total_actual += p
        
        # Sort back by original weight (Market Cap) for display
        target_data.sort(key=lambda x: x['Market Cap (M)'], reverse=True)
        
        res_df = pd.DataFrame(target_data).drop(columns=['remainder'])
        
        # --- DISPLAY ---
        st.success(f"Processing complete for {len(res_df)} companies. Cash optimization applied.")
        c1, c2, c3 = st.columns(3)
        c1.metric("Target (PKR)", f"{investment:,.2f}")
        c2.metric("Actually Invested", f"{total_actual:,.2f}")
        c3.metric("Remaining Cash", f"{remaining:,.2f}")
        
        st.dataframe(res_df.style.format({"Market Cap (M)": "{:,.0f}", "Allocation (%)": "{:.2f}%", "Price (PKR)": "{:,.2f}", "Invested (PKR)": "{:,.2f}"}), use_container_width=True)
        
        # Export Logic
        summary_rows = pd.DataFrame([
            {"Symbol": "", "Invested (PKR)": None},
            {"Symbol": "--- SUMMARY ---", "Invested (PKR)": None},
            {"Symbol": "Total Target Investment", "Invested (PKR)": investment},
            {"Symbol": "Total Actually Invested", "Invested (PKR)": total_actual},
            {"Symbol": "Remaining Cash (PKR)", "Invested (PKR)": remaining}
        ])
        export_df = pd.concat([res_df, summary_rows], ignore_index=True)
        
        csv_data = export_df.to_csv(index=False).encode('utf-8')
        html_data = f"""
        <h3>KMI-30 Portfolio Recommendation</h3>
        {res_df.to_html(index=False, border=1)}
        <br>
        <table border="1" style="border-collapse: collapse; width: 100%; text-align: left;">
            <tr style="background-color: #f2f2f2;"><th>Summary Item</th><th>Value (PKR)</th></tr>
            <tr><td>Total Target Investment</td><td><b>{investment:,.2f}</b></td></tr>
            <tr><td>Total Actually Invested</td><td><b>{total_actual:,.2f}</b></td></tr>
            <tr><td>Remaining Cash</td><td><b>{remaining:,.2f}</b></td></tr>
        </table>
        """
        
        st.divider()
        st.subheader("Download Portfolio")
        d1, d2 = st.columns(2)
        d1.download_button("Download CSV", csv_data, "portfolio.csv", "text/csv")
        d2.download_button("Download HTML", html_data, "portfolio.html", "text/html")

if __name__ == "__main__":
    main()
