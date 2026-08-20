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

def extract_from_pdf(file_bytes):
    all_data = []
    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                words = page.extract_words()
                if not words: continue
                lines = []
                current_line = [words[0]]
                for next_word in words[1:]:
                    if abs(next_word['top'] - current_line[0]['top']) < 3: current_line.append(next_word)
                    else:
                        lines.append(current_line)
                        current_line = [next_word]
                lines.append(current_line)
                
                for line_words in lines:
                    line_words.sort(key=lambda w: w['x0'])
                    row_text = " ".join([w['text'] for w in line_words])
                    if sum(c.isdigit() for c in row_text) < 3: continue
                    symbol, price, market_cap = "", "", ""
                    for w in line_words:
                        x0 = w['x0']
                        x1 = w['x1']
                        text = w['text']
                        if x0 < 80 and re.match(r'^[A-Z0-9]+$', text): symbol = text
                        elif 155 <= x0 < 240 and x1 > 190:
                            matches = re.findall(r'[\d,]+\.\d{2}', text)
                            price = matches[-1] if matches else (re.findall(r'[\d,]+(?:\.\d+)?', text)[-1] if re.findall(r'[\d,]+(?:\.\d+)?', text) else price)
                        elif 505 < x0 < 565: market_cap = text
                    if symbol and (price or market_cap):
                        all_data.append({"Symbol": symbol, "Price": price, "Market Cap (M)": market_cap})
    except Exception as e:
        st.error(f"Error reading PDF: {e}")
        return None
    return pd.DataFrame(all_data)

def extract_from_html(file_content):
    try:
        dfs = pd.read_html(io.BytesIO(file_content))
        if not dfs: return None
        best_df, best_score, keywords = None, -1, ['market cap', 'capitalization', 'price', 'symbol']
        for df in dfs:
            score = sum(2 for k in keywords if k in " ".join([str(c).lower() for c in df.columns]))
            if score > best_score: best_score, best_df = score, df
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

            # --- Locate columns by header name (robust to layout changes) ---
            # The PSX KMI-30 table headers are, in order:
            #   SYMBOL, NAME, LDCP, CURRENT, CHANGE, CHANGE (%),
            #   IDX WTG (%), IDX POINT, VOLUME, FREEFLOAT (M), MARKET CAP (M)
            header_names = [
                th.get_text(strip=True).lower()
                for th in table.find("thead").find_all("th")
            ]

            def _find_col(*keywords, default=None):
                """Return the index of the first header containing any keyword."""
                for i, name in enumerate(header_names):
                    if any(k in name for k in keywords):
                        return i
                return default

            # "current" is the live price; fall back to LDCP, then fixed position.
            sym_idx = _find_col("symbol", default=0)
            price_idx = _find_col("current", "price", default=None)
            if price_idx is None:
                price_idx = _find_col("ldcp", default=3)
            cap_idx = _find_col("market cap", default=10)

            def _cell_value(cell):
                """Prefer the machine-readable data-order attribute, else text."""
                if cell is None:
                    return ""
                return (cell.get("data-order") or cell.get_text(strip=True) or "").strip()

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

            if not data:
                st.error("The PSX data table was found but contained no rows.")
                return None
            return pd.DataFrame(data)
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
            with st.spinner("Extracting from file..."):
                df = extract_from_pdf(file_bytes) if uploaded_file.type == "application/pdf" else extract_from_html(file_bytes)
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
