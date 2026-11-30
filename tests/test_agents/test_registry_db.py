"""call_tool end to end against the Postgres test database (rolled back per test)."""

import json

import pytest
from sqlalchemy.orm import Session

import agents.tools.financials as financials
from agents.tools.financials import FinancialSummary
from agents.tools.registry import call_tool
from tests.test_agents.test_financial_summary_db import (
    FY25,
    FY26,
    INFO,
    _ingest,
    _period,
)

pytestmark = pytest.mark.integration


def test_financial_summary_through_call_tool(db_connection, db_session, monkeypatch):
    _ingest(
        db_session, "TCS.NS", INFO, [_period("annual", FY25), _period("annual", FY26)]
    )
    monkeypatch.setattr(
        financials,
        "get_read_session",
        lambda: Session(bind=db_connection, join_transaction_mode="create_savepoint"),
    )

    output = call_tool(
        "get_financial_summary",
        '{"symbol": "TCS.NS", "period_type": "annual", "periods": 2}',
    )

    result = FinancialSummary.model_validate_json(output)
    assert (result.symbol, result.periods_available) == ("TCS.NS", 2)
    assert [p.period_label for p in result.periods] == ["FY2026", "FY2025"]
    # Nulls are kept: an unreported EBIT is {"value": null, ..., "reason": "..."}
    ebit = json.loads(output)["periods"][0]["ebit_crore"]
    assert ebit["value"] is None and ebit["reason"]
