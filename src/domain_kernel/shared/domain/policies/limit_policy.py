"""Numeric constraints shared by operation inspection and execution."""


def page_limit(*, value: int, maximum: int | None = None) -> int:
    """Reject invalid page sizes without opening a cursor or touching storage."""
    if type(value) is not int or value < 1:
        raise ValueError("Page limit must be a positive integer")
    if maximum is not None and value > maximum:
        msg = f"Choose a page size between 1 and {maximum}."
        raise ValueError(msg)
    return value


def scope_budget(*, override: int | None, configured: int, field: str) -> int:
    """None inherits the configured ceiling for source selection."""
    if override is None:
        return configured
    if type(override) is not int:
        msg = f"{field} must be an integer"
        raise TypeError(msg)
    if not 1 <= override <= configured:
        msg = f"Use a positive override within the configured source limit of {configured}"
        raise ValueError(msg)
    return override
