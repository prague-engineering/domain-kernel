"""Distinguish a required operation from a recoverable provider failure."""


class FreshWorkRequiredError(Exception):
    """Stop offline recovery before optional stages can turn a miss into partial success."""
