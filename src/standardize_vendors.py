# ######################################################################
# #  Program     : standardize_vendors.py                             #
# #  Task        : Batch 16 - Python Task 6                           #
# #  Purpose     : Clean and fuzzy match vendor names, load matches   #
# #                to the database and queue the rest for review      #
# #  Author      : Darshana.K                                         #
# #  Mentor      : MadhanPrasad Mathivanan                            #
# #  Date        : 21-12-2026                                         #
# #  Input       : data/incoming/*.csv, config/settings.ini           #
# #  Output      : stg_standardized_vendor_invoices table,            #
# #                vendor_match_report table,                         #
# #                output/manual_review_vendors.csv,                  #
# #                logs/fuzzy_matching.log                            #
# #  Run         : python src/standardize_vendors.py                  #
# ######################################################################
#
# ######################################################################
# #  PSEUDOCODE                                                       #
# #  START                                                            #
# #    1. Read settings, start logging                                #
# #    2. Connect to database, create table                           #
# #    3. Load master vendors, clean their names                      #
# #    4. For each invoice:                                           #
# #         clean name                                                #
# #         exact match -> score 100, else fuzzy score                #
# #         score >= 85 -> matched, else review                       #
# #    5. Save matched rows to database                               #
# #    6. Save review rows to CSV                                     #
# #    7. Log result table and summary                                #
# #  END                                                              #
# ######################################################################

# ######################################################################
# #  PART 1 : IMPORTS                                                 #
# ######################################################################
# Standard library modules
import configparser
import logging
import re
import sys
from pathlib import Path

# Third-party modules
import pandas as pd
from rapidfuzz import fuzz, process
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL


# ######################################################################
# #  PART 2 : CONSTANTS                                               #
# ######################################################################
# Project root folder, so paths work from anywhere
BASE_DIR = Path(__file__).resolve().parent.parent
# Location of the settings file
CONFIG_FILE = BASE_DIR / "config" / "settings.ini"
# Destination table name
TABLE_NAME = "stg_standardized_vendor_invoices"
# Logger used instead of print()
logger = logging.getLogger(__name__)


# ######################################################################
# #  PART 3 : CONFIGURATION AND LOGGING                               #
# ######################################################################
# Read all settings from settings.ini
def load_config() -> configparser.ConfigParser:
    # Create the reader and load the file
    config = configparser.ConfigParser(interpolation=None)
    if not config.read(CONFIG_FILE, encoding="utf-8"):
        raise FileNotFoundError(f"Config file not found: {CONFIG_FILE}")
    return config


# Send logs to both the terminal and the log file
def setup_logging(log_file: Path) -> None:
    # Create the logs folder if it is missing
    log_file.parent.mkdir(parents=True, exist_ok=True)
    # Set log level, line format and both outputs
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(log_file, encoding="utf-8"),
        ],
    )


# ######################################################################
# #  PART 4 : DATABASE SETUP                                          #
# ######################################################################
# Build the PostgreSQL connection
def create_db_engine(config: configparser.ConfigParser):
    # Read the login details
    db = config["database"]
    # URL.create safely handles special characters in passwords
    url = URL.create(
        "postgresql+psycopg2",
        username=db["user"],
        password=db["password"],
        host=db["host"],
        port=db.getint("port"),
        database=db["dbname"],
    )
    return create_engine(url)


# Run the SQL file to create the table
def init_schema(engine, sql_file: Path) -> None:
    # Read the CREATE TABLE statement
    ddl = sql_file.read_text(encoding="utf-8")
    # Commits on success, rolls back on error
    with engine.begin() as conn:
        conn.execute(text(ddl))
    logger.info("Schema ready: %s", TABLE_NAME)


# ######################################################################
# #  PART 5 : NAME NORMALIZATION                                      #
# ######################################################################
# Turn a messy vendor name into a clean one
def normalize_vendor_name(text: str) -> str:
    # Lowercase and trim spaces
    name = text.lower().strip()
    # Expand short forms
    name = re.sub(r"\bpharma\b", "pharmaceuticals", name)
    name = re.sub(r"\bres\b", "research", name)
    # Remove legal suffixes (\b protects words like 'diagnostics')
    name = re.sub(
        r"\b(pvt|private|ltd|limited|inc|incorporated|llc|llp|corp|corporation|ag|gmbh)\b",
        "",
        name,
    )
    # Remove punctuation
    name = re.sub(r"[^a-z0-9\s]", " ", name)
    # Collapse extra spaces
    return re.sub(r"\s+", " ", name).strip()


# ######################################################################
# #  PART 6 : FUZZY MATCHING AND ROUTING                              #
# ######################################################################
# Map each clean master name to (vendor_id, vendor_name)
def build_master_lookup(master_csv: Path) -> dict:
    # Load the approved vendor list
    master = pd.read_csv(master_csv, dtype=str)
    return {
        normalize_vendor_name(row.vendor_name): (row.vendor_id, row.vendor_name)
        for row in master.itertuples(index=False)
    }


# Score every invoice and decide where it goes
def match_invoices(invoices: pd.DataFrame, lookup: dict, threshold: float):
    # One list for accepted rows, one for manual review
    matched, review = [], []

    # Process one invoice at a time
    for row in invoices.itertuples(index=False):
        # Clean the raw name the same way as master names
        clean = normalize_vendor_name(row.raw_vendor_name)
        # Default values if nothing is found
        best_key, score, method = None, 0.0, "FUZZY"

        # Exact match first, fuzzy match only if needed
        if clean in lookup:
            best_key, score, method = clean, 100.0, "EXACT"
        else:
            # token_sort_ratio ignores word order
            result = process.extractOne(clean, lookup.keys(), scorer=fuzz.token_sort_ratio)
            if result is not None:
                best_key, score = result[0], round(result[1], 2)

        # Details of the closest master vendor
        vendor_id, vendor_name = lookup.get(best_key, (None, None))
        # Fields common to both lists
        base = {
            "invoice_id": row.invoice_id,
            "raw_vendor_name": row.raw_vendor_name,
            "invoice_amount_usd": row.invoice_amount_usd,
            "invoice_date": row.invoice_date,
        }

        # At or above threshold is matched, below goes to review
        if best_key is not None and score >= threshold:
            matched.append({**base, "matched_vendor_id": vendor_id,
                            "matched_vendor_name": vendor_name,
                            "similarity_score": score, "match_method": method})
        else:
            review.append({**base, "candidate_vendor_id": vendor_id,
                           "candidate_vendor_name": vendor_name,
                           "similarity_score": score, "match_method": "REJECTED"})

        # Record the score of every invoice
        logger.info("%s | %s | score=%.2f", row.invoice_id, clean, score)

    return matched, review


# ######################################################################
# #  PART 7 : SAVE RESULTS                                            #
# ######################################################################
# Delete old rows and insert new ones in one transaction
def save_matches(engine, matched: list) -> None:
    with engine.begin() as conn:
        # Clear the previous run so IDs do not clash
        conn.execute(text(f"DELETE FROM {TABLE_NAME}"))
        # Insert only if there is something to load
        if matched:
            pd.DataFrame(matched).to_sql(
                name=TABLE_NAME, con=conn, if_exists="append", index=False
            )
    logger.info("Loaded %d rows into %s", len(matched), TABLE_NAME)


# Write unmatched invoices to the review CSV
def export_review(review: list, review_csv: Path) -> None:
    # Fixed columns, so the header exists even with no rows
    columns = ["invoice_id", "raw_vendor_name", "invoice_amount_usd", "invoice_date",
               "candidate_vendor_id", "candidate_vendor_name",
               "similarity_score", "match_method"]
    # Create the output folder if it is missing
    review_csv.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(review, columns=columns).to_csv(review_csv, index=False)
    logger.info("Manual review file written: %s", review_csv)


# Show every invoice and its result as a table in the log
def log_result_table(matched: list, review: list) -> pd.DataFrame:
    header = ["Invoice ID", "Raw Vendor Name", "Matched Master ID",
              "Matched Master Name", "Match Method", "Score", "Routing Action"]
    rows = []

    # Put both lists together in invoice order
    for item in sorted(matched + review, key=lambda r: r["invoice_id"]):
        if item["match_method"] == "REJECTED":
            vendor_id, vendor_name = "None / Unmatched", "Closest Candidate"
            action = "CSV Export (manual_review_vendors.csv)"
        else:
            vendor_id = item["matched_vendor_id"]
            vendor_name = item["matched_vendor_name"]
            action = f"DB Load ({TABLE_NAME})"
        rows.append([item["invoice_id"], item["raw_vendor_name"].strip(), vendor_id,
                     vendor_name, item["match_method"],
                     f"{item['similarity_score']:.2f}", action])

    # Width of each column is its longest value
    widths = [max(len(str(v)) for v in col) for col in zip(header, *rows)]

    def fmt(values):
        return "| " + " | ".join(str(v).ljust(w) for v, w in zip(values, widths)) + " |"

    divider = "|" + "|".join("-" * (w + 2) for w in widths) + "|"
    table = "\n".join([fmt(header), divider] + [fmt(r) for r in rows])
    logger.info("RESULT TABLE\n%s", table)
    return pd.DataFrame(rows, columns=header)


# Save the result table so it can be viewed in pgAdmin
def save_report(engine, report: pd.DataFrame) -> None:
    # "replace" rebuilds the report table on every run
    with engine.begin() as conn:
        report.to_sql(name="vendor_match_report", con=conn, if_exists="replace", index=False)
    logger.info("Report saved to table vendor_match_report")


# ######################################################################
# #  PART 8 : MAIN PIPELINE                                           #
# ######################################################################
# Run all the steps in order
def main() -> None:
    # Load settings and build full file paths
    config = load_config()
    paths = {key: BASE_DIR / value for key, value in config["paths"].items()}
    setup_logging(paths["log_file"])

    # Any error is logged and the script exits with code 1
    try:
        # Read threshold and prepare the database
        threshold = config.getfloat("matching", "auto_match_threshold")
        engine = create_db_engine(config)
        init_schema(engine, paths["sql_init_file"])

        # Read both input files
        lookup = build_master_lookup(paths["master_vendors_csv"])
        invoices = pd.read_csv(paths["raw_invoices_csv"], dtype={"invoice_id": str, "raw_vendor_name": str})
        invoices["invoice_date"] = pd.to_datetime(invoices["invoice_date"]).dt.date

        # Match, save and export
        matched, review = match_invoices(invoices, lookup, threshold)
        save_matches(engine, matched)
        export_review(review, paths["manual_review_csv"])

        report = log_result_table(matched, review)
        save_report(engine, report)

        # Count results for the summary
        exact = sum(1 for m in matched if m["match_method"] == "EXACT")
        logger.info("SUMMARY | total=%d | exact=%d | fuzzy=%d | manual_review=%d",
                    len(invoices), exact, len(matched) - exact, len(review))
    except Exception:
        logger.exception("Pipeline failed")
        sys.exit(1)


# Run only when the file is executed directly
if __name__ == "__main__":
    main()