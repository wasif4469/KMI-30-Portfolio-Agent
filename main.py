import argparse
import sys
import math
import pdfplumber
import pandas as pd
import os
import re
from tabulate import tabulate

def extract_data(file_path):
    """
    Extracts tabular data from either a PDF or an HTML file.
    Returns a pandas DataFrame.
    """
    ext = os.path.splitext(file_path)[1].lower()
    
    if ext in ['.html', '.htm']:
        return extract_from_html(file_path)
    elif ext == '.pdf':
        return extract_from_pdf(file_path)
    else:
        print(f"Error: Unsupported file extension '{ext}'. Only .pdf and .html are supported.")
        sys.exit(1)

def extract_from_html(file_path):
    print("Detected HTML file. Extracting tables...")
    try:
        dfs = pd.read_html(file_path)
        if not dfs:
            print("No tables found in the HTML file.")
            sys.exit(1)
        
        best_df = None
        best_score = -1
        keywords = ['market cap', 'capitalization', 'price', 'symbol', 'weight']
        
        for df in dfs:
            score = 0
            cols_str = " ".join([str(c).lower() for c in df.columns]).lower()
            for k in keywords:
                if k in cols_str:
                    score += 2
            
            sample_data = df.head(5).to_string().lower()
            for k in keywords:
                if k in sample_data:
                    score += 1
            
            if score > best_score:
                best_score = score
                best_df = df
        
        if best_df is not None and best_score > 0:
            if isinstance(best_df.columns, pd.MultiIndex):
                best_df.columns = ['_'.join(col).strip() for col in best_df.columns.values]
            return best_df
        else:
            return max(dfs, key=len)
            
    except Exception as e:
        print(f"Error reading HTML: {e}")
        sys.exit(1)

def extract_from_pdf(file_path):
    print("Detected PDF file. Extracting components via coordinates...")
    all_data = []
    
    try:
        with pdfplumber.open(file_path) as pdf:
            for page in pdf.pages:
                words = page.extract_words()
                if not words:
                    continue
                
                # Group words into lines based on 'top' coordinate
                lines = []
                if words:
                    current_line = [words[0]]
                    for next_word in words[1:]:
                        if abs(next_word['top'] - current_line[0]['top']) < 3:
                            current_line.append(next_word)
                        else:
                            lines.append(current_line)
                            current_line = [next_word]
                    lines.append(current_line)
                
                for line_words in lines:
                    line_words.sort(key=lambda w: w['x0'])
                    row_text = " ".join([w['text'] for w in line_words])
                    
                    if sum(c.isdigit() for c in row_text) < 3:
                        continue
                        
                    symbol = ""
                    price = ""
                    market_cap = ""
                    
                    for w in line_words:
                        x0 = w['x0']
                        x1 = w['x1']
                        text = w['text']
                        
                        # Symbol: ~35
                        if x0 < 80:
                            if re.match(r'^[A-Z0-9]+$', text): # Symbols are usually all caps
                                symbol = text
                        # Price range: usually around x=190-240
                        elif 155 <= x0 < 240:
                            if x1 > 190:
                                matches = re.findall(r'[\d,]+\.\d{2}', text)
                                if len(matches) >= 2:
                                    price = matches[-1]
                                elif len(matches) == 1:
                                    price = matches[0]
                                else:
                                    m2 = re.findall(r'[\d,]+(?:\.\d+)?', text)
                                    price = m2[-1] if m2 else price
                        # Market Cap: Usually at the far right approx x=510-560
                        elif 505 < x0 < 565:
                            market_cap = text
                            
                    if symbol and (price or market_cap):
                        all_data.append({
                            "Symbol": symbol,
                            "Price": price,
                            "Market Cap (M)": market_cap
                        })
                        
    except Exception as e:
        print(f"Error reading PDF: {e}")
        sys.exit(1)
        
    if not all_data:
        print("Could not extract any data rows from the PDF.")
        sys.exit(1)
        
    return pd.DataFrame(all_data)

def clean_numeric(val):
    if val is None or val == "":
        return 0.0
    if not isinstance(val, str):
        try:
            return float(val)
        except:
            return 0.0
    # Remove %, commas, spaces, currency symbols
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

def main():
    parser = argparse.ArgumentParser(description="KMI-30 Portfolio Investment Agent (Market Cap Based)")
    parser.add_argument("file_path", help="Path to the PDF or HTML file containing KMI-30 snapshot")
    parser.add_argument("investment", type=float, help="Total amount to invest")
    parser.add_argument("--top_n", type=int, default=20, help="Number of top companies by Market Cap")
    parser.add_argument("--output", help="Optional path to save results (e.g., results.csv or results.html)")
    
    args = parser.parse_args()
    
    if not os.path.exists(args.file_path):
        print(f"Error: File '{args.file_path}' not found.")
        sys.exit(1)
        
    print(f"Processing {args.file_path}...")
    df = extract_data(args.file_path)
    
    # Identify key columns
    symbol_col = find_column(df, ['symbol', 'ticker', 'company', 'name'])
    cap_col = find_column(df, ['market', 'cap', 'capitalization'])
    price_col = find_column(df, ['price', 'current', 'last', 'val'])
    
    if not all([symbol_col, cap_col, price_col]):
        print("Error: Could not identify necessary columns (Symbol, Market Cap, Price).")
        print(f"Columns found: {list(df.columns)}")
        sys.exit(1)
        
    # Clean the data
    df[cap_col] = df[cap_col].apply(clean_numeric)
    df[price_col] = df[price_col].apply(clean_numeric)
    
    # Filter and sort by Market Cap
    df = df[df[cap_col] > 0]
    df_top = df.sort_values(by=cap_col, ascending=False).head(args.top_n).copy()
    
    if len(df_top) == 0:
        print("No valid companies found.")
        sys.exit(1)
        
    print(f"Successfully selected top {len(df_top)} companies by Market Capitalization.")
    
    # Normalize allocation based on Market Cap
    total_market_cap = df_top[cap_col].sum()
    df_top['Allocation Weight'] = df_top[cap_col] / total_market_cap
    
    results = []
    total_spent = 0.0
    
    for _, row in df_top.iterrows():
        symbol = row[symbol_col]
        price = row[price_col]
        alloc_weight = row['Allocation Weight']
        market_cap = row[cap_col]
        
        target_allocation = args.investment * alloc_weight
        
        if price <= 0:
            shares = 0
            actual_investment = 0.0
        else:
            shares = math.floor(target_allocation / price)
            actual_investment = shares * price
        
        total_spent += actual_investment
        
        results.append({
            "Symbol": symbol,
            "Market Cap (M)": f"{market_cap:,.0f}",
            "Investment Mix (%)": f"{alloc_weight * 100:.2f}%",
            "Price": f"{price:,.2f}",
            "Shares to Buy": shares,
            "Actual Investment": f"{actual_investment:,.2f}"
        })
        
    res_df = pd.DataFrame(results)
    
    print("\n--- RECOMMENDED PORTFOLIO ALLOCATION (BY MARKET CAP) ---")
    print(tabulate(results, headers="keys", tablefmt="grid"))
    
    remaining = args.investment - total_spent
    print(f"\nTotal Target Investment: {args.investment:,.2f}")
    print(f"Total Actual Investment: {total_spent:,.2f}")
    print(f"Remaining Cash: {remaining:,.2f}\n")
    
    if args.output:
        out_ext = os.path.splitext(args.output)[1].lower()
        if out_ext == '.csv':
            res_df.to_csv(args.output, index=False)
        elif out_ext in ['.html', '.htm']:
            res_df.to_html(args.output, index=False)
        else:
            res_df.to_csv(args.output + ".csv", index=False)
        print(f"Results saved to {args.output}")

if __name__ == "__main__":
    main()
