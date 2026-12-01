"""compute_ratios: the finance logic, with numbers you can check by hand."""

from datetime import date
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from data.ingestion.ratios import RATIO_COLUMNS, compute_ratios

FY25, FY26 = date(2025, 3, 31), date(2026, 3, 31)


def test_hand_made_row(ratio_inputs):
    fin, prices = ratio_inputs
    # net income 100, equity 500, EPS 10, price 200, debt 100, EBIT 150, capital 800
    r = compute_ratios(
        fin({"period_date": FY26}), prices((FY26, 200.0)), is_financial=False
    )
    assert r.loc[0, "roe"] == pytest.approx(0.20)
    assert r.loc[0, "pe_ratio"] == pytest.approx(20.0)
    assert r.loc[0, "pb_ratio"] == pytest.approx(4.0)
    assert r.loc[0, "debt_to_equity"] == pytest.approx(0.20)
    assert r.loc[0, "roce"] == pytest.approx(0.1875)


def test_decimal_inputs_from_the_database_work(ratio_inputs):
    fin, prices = ratio_inputs
    f = fin(
        {
            "period_date": FY26,
            "net_income": Decimal("100"),
            "stockholders_equity": Decimal("500"),
        }
    )
    r = compute_ratios(f, prices((FY26, Decimal("200.0000"))), is_financial=False)
    assert r.loc[0, "roe"] == pytest.approx(0.20)
    assert r.loc[0, "pe_ratio"] == pytest.approx(20.0)


def test_share_basis_mismatch_nulls_pe_and_pb(ratio_inputs):
    fin, prices = ratio_inputs
    # Older year: EPS 20 on the same net income -> half the implied shares
    f = fin({"period_date": FY25, "eps": 20.0}, {"period_date": FY26, "eps": 10.0})
    r = compute_ratios(f, prices((FY25, 200.0), (FY26, 200.0)), is_financial=False)
    assert r["pe_ratio"].isna().tolist() == [True, False]
    assert r["pb_ratio"].isna().tolist() == [True, False]
    assert r["roe"].notna().all()  # ROE doesn't use EPS


@pytest.mark.parametrize("is_financial", [True, None])
def test_financial_or_unknown_sector_skips_de_and_roce(ratio_inputs, is_financial):
    fin, prices = ratio_inputs
    r = compute_ratios(fin({"period_date": FY26}), prices((FY26, 200.0)), is_financial)
    assert r[["debt_to_equity", "roce"]].isna().all(axis=None)
    assert r.loc[0, "roe"] == pytest.approx(0.20)


@pytest.mark.parametrize("value", [0.0, -50.0])
@pytest.mark.parametrize(
    "column, nulled",
    [
        ("stockholders_equity", ["roe", "debt_to_equity", "pb_ratio"]),
        ("eps", ["pe_ratio", "pb_ratio"]),
        # Overridden below so capital employed = total assets - liabilities = value
        ("current_liabilities", ["roce"]),
    ],
)
def test_zero_or_negative_denominator_gives_null_never_inf(
    ratio_inputs, column, nulled, value
):
    fin, prices = ratio_inputs
    override = 1000.0 - value if column == "current_liabilities" else value
    r = compute_ratios(
        fin({"period_date": FY26, column: override}), prices((FY26, 200.0)), False
    )
    assert r[nulled].isna().all(axis=None)
    assert not np.isinf(r[RATIO_COLUMNS].to_numpy(dtype=float)).any()


def test_last_close_within_7_days_is_used(ratio_inputs):
    fin, prices = ratio_inputs
    period_end = date(2025, 3, 30)  # a Sunday
    r = compute_ratios(
        fin({"period_date": period_end}),
        prices((date(2025, 3, 23), 300.0), (date(2025, 3, 28), 200.0)),
        is_financial=False,
    )
    # Friday's close, not the older one
    assert r.loc[0, "pe_ratio"] == pytest.approx(20.0)


def test_no_price_within_7_days_gives_null_pe(ratio_inputs):
    fin, prices = ratio_inputs
    r = compute_ratios(
        fin({"period_date": FY26}), prices((date(2026, 3, 23), 200.0)), False
    )
    assert pd.isna(r.loc[0, "pe_ratio"])
    assert r.loc[0, "roe"] == pytest.approx(0.20)


# ── ratio_notes: why each NULL ratio is NULL ──────────────────────────────────


def _notes(ratio_inputs, is_financial=False, prices=None, *rows):
    fin, make_prices = ratio_inputs
    rows = rows or ({"period_date": FY26},)
    r = compute_ratios(
        fin(*rows),
        prices if prices is not None else make_prices((FY26, 200.0)),
        is_financial,
    )
    return r


def test_clean_row_has_no_notes(ratio_inputs):
    assert _notes(ratio_inputs).loc[0, "ratio_notes"] is None


@pytest.mark.parametrize(
    "is_financial, code", [(True, "financial_sector"), (None, "sector_unknown")]
)
def test_sector_reasons(ratio_inputs, is_financial, code):
    notes = _notes(ratio_inputs, is_financial).loc[0, "ratio_notes"]
    assert notes == {"debt_to_equity": code, "roce": code}


def test_bank_reports_sector_before_missing_input(ratio_inputs):
    # Debt is missing too, but the sector rule would null D/E regardless
    r = _notes(
        ratio_inputs, True, None, {"period_date": FY26, "total_debt": float("nan")}
    )
    assert r.loc[0, "ratio_notes"]["debt_to_equity"] == "financial_sector"


@pytest.mark.parametrize(
    "row, expected",
    [
        ({"ebit": float("nan")}, {"roce": "missing_input"}),
        (
            {"net_income": float("nan")},
            {
                "roe": "missing_input",
                "pe_ratio": "missing_input",
                "pb_ratio": "missing_input",
            },
        ),
        (
            {"stockholders_equity": 0.0},
            {
                "roe": "non_positive_equity",
                "debt_to_equity": "non_positive_equity",
                "pb_ratio": "non_positive_equity",
            },
        ),
        ({"current_liabilities": 1000.0}, {"roce": "non_positive_capital_employed"}),
        (
            {"net_income": -100.0, "eps": -10.0},
            {"pe_ratio": "loss_year", "pb_ratio": "loss_year"},
        ),
    ],
)
def test_input_reasons(ratio_inputs, row, expected):
    r = _notes(ratio_inputs, False, None, {"period_date": FY26, **row})
    assert r.loc[0, "ratio_notes"] == expected


def test_no_price_reason(ratio_inputs):
    _, make_prices = ratio_inputs
    r = _notes(ratio_inputs, False, make_prices((date(2026, 3, 1), 200.0)))
    assert r.loc[0, "ratio_notes"] == {
        "pe_ratio": "no_price_near_period_end",
        "pb_ratio": "no_price_near_period_end",
    }


def test_share_basis_reason(ratio_inputs):
    _, make_prices = ratio_inputs
    r = _notes(
        ratio_inputs,
        False,
        make_prices((FY25, 200.0), (FY26, 200.0)),
        {"period_date": FY25, "eps": 20.0},
        {"period_date": FY26, "eps": 10.0},
    )
    assert r["ratio_notes"].tolist() == [
        {"pe_ratio": "share_basis_mismatch", "pb_ratio": "share_basis_mismatch"},
        None,
    ]


@pytest.mark.parametrize("is_financial", [True, False, None])
@pytest.mark.parametrize(
    "row",
    [
        {},
        {"stockholders_equity": -5.0, "eps": -1.0},
        {
            "net_income": float("nan"),
            "ebit": float("nan"),
            "current_liabilities": 2000.0,
        },
        {"eps": float("nan"), "total_debt": float("nan")},
    ],
)
def test_every_null_ratio_has_exactly_one_note(ratio_inputs, is_financial, row):
    r = _notes(ratio_inputs, is_financial, None, {"period_date": FY26, **row})
    notes = r.loc[0, "ratio_notes"] or {}
    assert set(notes) == {c for c in RATIO_COLUMNS if pd.isna(r.loc[0, c])}


@pytest.mark.parametrize("currency", ["USD", None])
def test_non_inr_statements_null_pe_and_pb_only(ratio_inputs, currency):
    # A rupee price over a dollar EPS is meaningless; ROE, ROCE and D/E divide
    # two figures in the same currency, so the currency cancels
    fin, prices = ratio_inputs
    r = compute_ratios(
        fin({"period_date": FY26}), prices((FY26, 200.0)), False, currency
    )
    assert r[["pe_ratio", "pb_ratio"]].isna().all(axis=None)
    assert r.loc[0, "ratio_notes"] == {
        "pe_ratio": "non_inr_reporting",
        "pb_ratio": "non_inr_reporting",
    }
    assert r.loc[0, "roe"] == pytest.approx(0.20)
    assert r.loc[0, "debt_to_equity"] == pytest.approx(0.20)
    assert r.loc[0, "roce"] == pytest.approx(0.1875)


def test_non_inr_outranks_other_pe_reasons(ratio_inputs):
    # A loss year in USD: the currency would null P/E even with a profit
    fin, prices = ratio_inputs
    r = compute_ratios(
        fin({"period_date": FY26, "eps": -5.0, "net_income": -50.0}),
        prices((FY26, 200.0)),
        False,
        "USD",
    )
    assert r.loc[0, "ratio_notes"]["pe_ratio"] == "non_inr_reporting"
