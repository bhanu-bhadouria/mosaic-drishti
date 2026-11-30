"""Caveats shared by more than one tool, so their wording stays identical."""

from agents.tools.schemas import Caveat

SECTOR_UNKNOWN = Caveat(
    code="sector_unknown",
    message="Sector unknown; D/E and ROCE were not computed for this stock.",
)
