name: Update PKM Restorasi Monitoring

on:
  schedule:
    # Jalan otomatis setiap tanggal 5 pukul 02:30 UTC (09:30 WIB)
    - cron: '30 2 5 * *'
  workflow_dispatch: # Agar bisa dijalankan manual kapan saja

permissions:
  contents: write

jobs:
  process-pkm-alerts:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repository
        uses: actions/checkout@v4

      - name: Setup Python
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install dependencies
        run: pip install -r requirements.txt

      - name: Run PKM Batch Processing
        env:
          GEE_SERVICE_ACCOUNT_JSON: ${{ secrets.GEE_SERVICE_ACCOUNT_JSON }}
        run: python batch_pkm.py

      - name: Commit & Push Data Results
        run: |
          git config --local user.email "github-actions[bot]@https://github.com"
          git config --local user.name "github-actions[bot]"
          git add data/*.fgb data/*.csv
          git diff --quiet && git diff --staged --quiet || (git commit -m "Auto-update PKM monitoring data" && git push)

