"""
Indian fiscal-year labels for financial periods (the fiscal year ends 31 March).

A date that doesn't fit the convention gets a plain "ending <date>" label rather
than being forced into one.
"""

from datetime import date

# Quarter-end (month, day) -> (quarter, fiscal year offset from the calendar year)
_QUARTERS = {(6, 30): (1, 1), (9, 30): (2, 1), (12, 31): (3, 1), (3, 31): (4, 0)}


def fiscal_label(period_type: str, period_date: date) -> str:
    """FY2026 for an annual period ending 31 March 2026; Q1 FY2027 for June 2026."""
    if period_type == "annual":
        if (period_date.month, period_date.day) == (3, 31):
            return f"FY{period_date.year}"
        return f"FY ending {period_date.isoformat()}"

    quarter = _QUARTERS.get((period_date.month, period_date.day))
    if quarter is None:
        return f"Quarter ending {period_date.isoformat()}"
    number, offset = quarter
    return f"Q{number} FY{period_date.year + offset}"
