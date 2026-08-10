# KMI-30 Portfolio Investment Agent

A web-based tool to optimize Shariah-compliant stock portfolios based on KMI-30 Index data. The application can either extract data from uploaded PDF/HTML snapshots or fetch **live real-time data** directly from the Pakistan Stock Exchange (PSX) portal.

## Features

- **Dual Data Sources**: 
    - **Upload**: Process local KMI-30 snapshots (PDF or HTML).
    - **Live Scrape**: Fetch current prices and market caps directly from the PSX Data Portal.
- **Customizable Allocation**: Choose from Top 5, 10, 15, 20, or 30 companies to invest in.
- **Market Cap Weighting**: Automatically distributes your investment based on the relative Market Capitalization of the selected companies.
- **Comprehensive Exports**: Download your recommended portfolio as an HTML page or a CSV file, complete with a **Financial Summary** (Total Invested, Remaining Cash).
- **Pro UI**: Clean, interactive interface built with Streamlit for a great user experience.

## How to Run Locally

1. **Clone the repository**:
   ```bash
   git clone https://github.com/your-username/KMI30-Portfolio-Agent.git
   cd KMI30-Portfolio-Agent
   ```

2. **Install dependencies**:
   ```bash
   python -m pip install -r requirements.txt
   ```

3. **Launch the app**:
   ```bash
   python -m streamlit run app.py
   ```

## GitHub & Deployment Instructions

This project is structured for immediate deployment on **Streamlit Cloud**:

1. Upload these files to a public GitHub repository.
2. Sign in to [Streamlit Cloud](https://share.streamlit.io/).
3. Connect your repository and deploy `app.py`.

## Technology Stack

- **UI**: [Streamlit](https://streamlit.io/)
- **Scraping**: [BeautifulSoup4](https://www.crummy.com/software/BeautifulSoup/) & [Requests](https://requests.readthedocs.io/)
- **PDF Extraction**: [pdfplumber](https://github.com/jsvine/pdfplumber)
- **Data Processing**: [Pandas](https://pandas.pydata.org/)

## Run project
# Create a venv named .venv (or any name you like)
python -m venv .venv
# Activate it
.\.venv\Scripts\Activate.ps1   # PowerShell
# or
.\.venv\Scripts\activate.bat   # Command Prompt
# Then install requirements inside the venv
pip install -r requirements.txt
# Finally run the app
streamlit run app.py

## License

MIT License
