# Batch 16 Task 6: Fuzzy Vendor Entity Standardization

Cleans vendor names, fuzzy matches them to a master list with rapidfuzz,
loads matches (score >= 85) into PostgreSQL and sends the rest to manual review.

## Setup

1. Create the database `pharma_ops_db` in PostgreSQL.
2. Copy `config/settings.example.ini` to `config/settings.ini` and add your login.
3. Install the packages:

```
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Run

```
.\.venv\Scripts\python.exe src\standardize_vendors.py
```

## Output

- `stg_standardized_vendor_invoices`: 6 matched invoices
- `vendor_match_report`: all 8 invoices with their results
- `output/manual_review_vendors.csv`: 2 invoices for review
- `logs/fuzzy_matching.log`: run log