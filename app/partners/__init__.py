"""
Partner domain package.

``app/partners`` used to hold only PyQt5 dialogs (``partner_dialog.py``,
``partner_main_widget.py``). The domain layer of the partner module lives here
now, next to them but free of any GUI import, so the API can use it headless:

* ``errors``   — typed domain failures carrying their HTTP status
* ``schemas``  — Pydantic payloads / responses
* ``service``  — the business rules

The desktop dialogs keep working unchanged: they call the CRUD directly, and
the service layer is a thin, additive wrapper over the same CRUD.
"""

from __future__ import annotations

__all__ = ["errors", "schemas", "service"]
