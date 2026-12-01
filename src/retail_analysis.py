"""Reusable cleaning and market-basket analysis helpers for UCI Online Retail."""

import numpy as np
import pandas as pd

REQUIRED_COLUMNS = (
    "InvoiceNo",
    "StockCode",
    "Description",
    "Quantity",
    "InvoiceDate",
    "UnitPrice",
    "CustomerID",
    "Country",
)

RULE_COLUMNS = [
    "Antecedent code",
    "Consequent code",
    "Antecedent",
    "Consequent",
    "Support",
    "Confidence",
    "Lift",
]


def clean_retail_transactions(raw):
    """Clean a copy of the source workbook and return audit summaries.

    The input DataFrame is never modified. CustomerID is intentionally not
    required for invoice-level analysis and missing IDs are retained.
    """
    if not isinstance(raw, pd.DataFrame):
        raise TypeError("raw must be a pandas DataFrame")
    missing = [column for column in REQUIRED_COLUMNS if column not in raw.columns]
    if missing:
        raise ValueError(f"Required source columns are missing: {missing}")

    work = raw.copy()
    for column in ("InvoiceNo", "StockCode", "Description", "Country"):
        work[column] = work[column].astype("string").str.strip()
    work["Quantity"] = pd.to_numeric(work["Quantity"], errors="coerce")
    work["UnitPrice"] = pd.to_numeric(work["UnitPrice"], errors="coerce")
    work["InvoiceDate"] = pd.to_datetime(work["InvoiceDate"], errors="coerce")

    source_exception_summary = pd.DataFrame(
        [
            ["Exact duplicate rows", int(work.duplicated().sum()), "Exact repeated source records"],
            ["Cancellation invoice rows", int(work["InvoiceNo"].str.upper().str.startswith("C", na=False).sum()), "Invoice numbers beginning with C"],
            ["Negative quantity rows", int((work["Quantity"] < 0).sum()), "Returns or quantity adjustments"],
            ["Zero quantity rows", int((work["Quantity"] == 0).sum()), "No positive units recorded"],
            ["Negative unit-price rows", int((work["UnitPrice"] < 0).sum()), "Negative price adjustments"],
            ["Zero unit-price rows", int((work["UnitPrice"] == 0).sum()), "Zero-priced lines"],
            ["Missing CustomerID rows", int(work["CustomerID"].isna().sum()), "Limits customer-level analysis, but not invoice-level baskets"],
            ["Non-finite numeric rows", int((~np.isfinite(work["Quantity"]) | ~np.isfinite(work["UnitPrice"])).sum()), "Invalid infinite numeric values"],
        ],
        columns=["Source condition", "Rows", "Interpretation"],
    )

    cleaning_log = []

    def log_step(step_name, before_rows, after_rows, reason):
        cleaning_log.append(
            {
                "Step": step_name,
                "Rows before": int(before_rows),
                "Rows removed": int(before_rows - after_rows),
                "Rows after": int(after_rows),
                "Reason": reason,
            }
        )

    before = len(work)
    work = work.drop_duplicates().copy()
    log_step(
        "Remove exact duplicate rows",
        before,
        len(work),
        "Exact duplicate lines do not add new transaction information.",
    )

    before = len(work)
    is_cancelled = work["InvoiceNo"].str.upper().str.startswith("C", na=False)
    work = work.loc[~is_cancelled].copy()
    log_step(
        "Remove cancellation invoices",
        before,
        len(work),
        "Cancellation invoices are not treated as positive sales lines.",
    )

    before = len(work)
    required_for_sales = [
        "InvoiceNo",
        "StockCode",
        "Description",
        "InvoiceDate",
        "Country",
    ]
    valid_required = work[required_for_sales].notna().all(axis=1)
    for column in ("InvoiceNo", "StockCode", "Description", "Country"):
        valid_required &= work[column].str.strip().ne("")
    work = work.loc[valid_required].copy()
    log_step(
        "Remove missing essential fields",
        before,
        len(work),
        "Invoice, item, description, date and country are needed for these summaries.",
    )

    before = len(work)
    valid_numbers = (
        work["Quantity"].notna()
        & work["UnitPrice"].notna()
        & np.isfinite(work["Quantity"])
        & np.isfinite(work["UnitPrice"])
    )
    work = work.loc[valid_numbers].copy()
    log_step(
        "Remove invalid or non-finite numeric values",
        before,
        len(work),
        "Quantity and unit price must be finite numeric values.",
    )

    before = len(work)
    finite_line_value = np.isfinite(work["Quantity"] * work["UnitPrice"])
    work = work.loc[finite_line_value].copy()
    log_step(
        "Remove non-finite line values",
        before,
        len(work),
        "Quantity multiplied by unit price must produce a finite line value.",
    )

    before = len(work)
    work = work.loc[work["Quantity"] > 0].copy()
    log_step(
        "Keep positive quantities",
        before,
        len(work),
        "Negative or zero quantities can represent returns or adjustments.",
    )

    before = len(work)
    work = work.loc[work["UnitPrice"] > 0].copy()
    log_step(
        "Keep positive unit prices",
        before,
        len(work),
        "Zero or negative prices are not used for positive-line sales value.",
    )

    clean = work
    clean["LineValue"] = clean["Quantity"] * clean["UnitPrice"]
    clean["Month"] = clean["InvoiceDate"].dt.to_period("M").astype(str)
    clean["Weekday"] = clean["InvoiceDate"].dt.day_name()

    return clean, source_exception_summary, pd.DataFrame(cleaning_log)


def build_basket_matrix(basket_lines, invoice_ids, item_codes):
    """Build a boolean invoice-by-product matrix using all eligible invoices."""
    required = {"InvoiceNo", "StockCode"}
    missing = sorted(required.difference(basket_lines.columns))
    if missing:
        raise ValueError(f"Basket lines are missing columns: {missing}")

    selected = basket_lines.loc[
        basket_lines["StockCode"].isin(item_codes),
        ["InvoiceNo", "StockCode"],
    ]
    matrix = pd.crosstab(
        selected["InvoiceNo"],
        selected["StockCode"],
    ).gt(0)
    return (
        matrix.reindex(
            index=invoice_ids,
            columns=item_codes,
            fill_value=False,
        )
        .fillna(False)
        .astype(bool)
    )


def calculate_association_rules(
    basket_matrix,
    item_name_map=None,
    min_support=0.0,
    min_confidence=0.0,
    min_lift=0.0,
):
    """Calculate both directions for each product pair and apply thresholds."""
    if not isinstance(basket_matrix, pd.DataFrame):
        raise TypeError("basket_matrix must be a pandas DataFrame")
    if basket_matrix.empty or basket_matrix.shape[1] < 2:
        all_rules = pd.DataFrame(columns=RULE_COLUMNS)
        return all_rules, all_rules.copy()
    if not basket_matrix.map(lambda value: isinstance(value, (bool, np.bool_))).all().all():
        raise ValueError("basket_matrix must contain boolean values")
    if not all(0 <= value <= 1 for value in (min_support, min_confidence)):
        raise ValueError("min_support and min_confidence must be between 0 and 1")
    if min_lift < 0:
        raise ValueError("min_lift must be non-negative")

    item_name_map = item_name_map or {}
    item_support = basket_matrix.mean(axis=0)
    candidate_rules = []
    codes = basket_matrix.columns.tolist()

    for index, item_a in enumerate(codes):
        for item_b in codes[index + 1 :]:
            pair_support = float(
                (basket_matrix[item_a] & basket_matrix[item_b]).mean()
            )
            if pair_support == 0:
                continue

            support_a = float(item_support[item_a])
            support_b = float(item_support[item_b])
            if support_a <= 0 or support_b <= 0:
                continue

            confidence_a_to_b = pair_support / support_a
            lift_a_to_b = confidence_a_to_b / support_b
            candidate_rules.append(
                {
                    "Antecedent code": item_a,
                    "Consequent code": item_b,
                    "Antecedent": item_name_map.get(item_a, str(item_a)),
                    "Consequent": item_name_map.get(item_b, str(item_b)),
                    "Support": pair_support,
                    "Confidence": confidence_a_to_b,
                    "Lift": lift_a_to_b,
                }
            )

            confidence_b_to_a = pair_support / support_b
            lift_b_to_a = confidence_b_to_a / support_a
            candidate_rules.append(
                {
                    "Antecedent code": item_b,
                    "Consequent code": item_a,
                    "Antecedent": item_name_map.get(item_b, str(item_b)),
                    "Consequent": item_name_map.get(item_a, str(item_a)),
                    "Support": pair_support,
                    "Confidence": confidence_b_to_a,
                    "Lift": lift_b_to_a,
                }
            )

    all_rules = pd.DataFrame(candidate_rules, columns=RULE_COLUMNS)
    rules = all_rules.loc[
        (all_rules["Support"] >= min_support)
        & (all_rules["Confidence"] >= min_confidence)
        & (all_rules["Lift"] > min_lift)
    ].sort_values(
        ["Lift", "Support"],
        ascending=False,
    ).reset_index(drop=True)
    return all_rules, rules
