import numpy as np
import pandas as pd
import pytest

from src.retail_analysis import (
    build_basket_matrix,
    calculate_association_rules,
    clean_retail_transactions,
)


def sample_transactions():
    return pd.DataFrame(
        [
            ["10001", "A", "Apple", 2, "2011-01-01", 1.5, None, "United Kingdom"],
            ["10001", "B", "Bread", 1, "2011-01-01", 2.0, "10", "United Kingdom"],
            ["10002", "A", "Apple", 1, "2011-01-02", 1.5, "11", "United Kingdom"],
            ["C10003", "C", "Cake", 1, "2011-01-03", 3.0, "12", "United Kingdom"],
            ["10004", "D", "Dates", -1, "2011-01-04", 4.0, "13", "United Kingdom"],
            ["10005", "E", "Eggs", 1, "2011-01-05", 0.0, "14", "United Kingdom"],
            ["10006", "F", "Fish", 1, "2011-01-06", np.inf, "15", "United Kingdom"],
        ],
        columns=[
            "InvoiceNo", "StockCode", "Description", "Quantity",
            "InvoiceDate", "UnitPrice", "CustomerID", "Country",
        ],
    )


def test_cleaning_preserves_source_and_keeps_missing_customer_id():
    raw = sample_transactions()
    original = raw.copy(deep=True)
    clean, exceptions, log = clean_retail_transactions(raw)

    pd.testing.assert_frame_equal(raw, original)
    assert clean["InvoiceNo"].tolist() == ["10001", "10001", "10002"]
    assert clean["CustomerID"].isna().sum() == 1
    assert clean["LineValue"].tolist() == [3.0, 2.0, 1.5]
    assert exceptions.loc[
        exceptions["Source condition"] == "Cancellation invoice rows", "Rows"
    ].iloc[0] == 1
    assert log["Rows after"].iloc[-1] == len(clean)


def test_cleaning_removes_exact_duplicate_rows():
    raw = sample_transactions()
    raw = pd.concat([raw, raw.iloc[[0]]], ignore_index=True)
    clean, exceptions, log = clean_retail_transactions(raw)
    assert exceptions.loc[
        exceptions["Source condition"] == "Exact duplicate rows", "Rows"
    ].iloc[0] == 1
    assert len(clean) == 3


def test_cleaning_rejects_missing_required_columns():
    with pytest.raises(ValueError, match="Required source columns"):
        clean_retail_transactions(pd.DataFrame({"InvoiceNo": ["1"]}))


def test_basket_matrix_retains_empty_invoice_denominator():
    lines = pd.DataFrame(
        {
            "InvoiceNo": ["1", "1", "2"],
            "StockCode": ["A", "B", "A"],
        }
    )
    matrix = build_basket_matrix(lines, invoice_ids=["1", "2", "3"], item_codes=["A", "B"])
    assert matrix.shape == (3, 2)
    assert matrix.loc["1"].tolist() == [True, True]
    assert matrix.loc["2"].tolist() == [True, False]
    assert matrix.loc["3"].tolist() == [False, False]
    assert matrix.dtypes.eq(bool).all()


def test_association_rules_calculate_support_confidence_and_lift():
    basket = pd.DataFrame(
        {
            "A": [True, True, False, False],
            "B": [True, True, False, False],
            "C": [False, False, True, True],
        }
    )
    all_rules, selected = calculate_association_rules(
        basket,
        item_name_map={"A": "Apple", "B": "Bread"},
        min_support=0.5,
        min_confidence=0.9,
        min_lift=1.5,
    )
    rule = all_rules.loc[
        (all_rules["Antecedent code"] == "A")
        & (all_rules["Consequent code"] == "B")
    ].iloc[0]
    assert rule["Support"] == pytest.approx(0.5)
    assert rule["Confidence"] == pytest.approx(1.0)
    assert rule["Lift"] == pytest.approx(2.0)
    assert rule["Antecedent"] == "Apple"
    assert len(selected) == 2


def test_association_rule_thresholds_filter_candidates():
    basket = pd.DataFrame(
        {
            "A": [True, True, False, False],
            "B": [True, True, False, False],
            "C": [False, False, True, True],
        }
    )
    _, selected = calculate_association_rules(
        basket,
        min_support=0.75,
        min_confidence=0.9,
        min_lift=1.5,
    )
    assert selected.empty


def test_association_rules_reject_non_boolean_matrix():
    basket = pd.DataFrame({"A": [1, 0], "B": [0, 1]})
    with pytest.raises(ValueError, match="boolean"):
        calculate_association_rules(basket)
