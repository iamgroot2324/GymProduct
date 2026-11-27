from __future__ import annotations

from sqlalchemy.exc import IntegrityError


def violates_constraint(exc: IntegrityError, constraint_name: str) -> bool:
    """True if the integrity error was raised by the named constraint/index.

    Constraint names are deterministic thanks to the metadata naming convention.
    """
    return constraint_name in str(exc.orig)
