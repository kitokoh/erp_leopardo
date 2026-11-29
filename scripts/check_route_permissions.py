#!/usr/bin/env python3
"""
Structural check: every business route must carry a permission gate.

Declaring a policy in ``app.security.policies`` proves nothing on its own — a
route that forgets its ``Depends(require_module_*)`` is simply open. This script
walks the real FastAPI route tree and reports every route that has no gate, so
"all routes are protected" is a measured fact rather than a claim.

A route counts as gated when one of its dependencies is a function whose name
starts with ``require_`` (the gates built by ``app.security.access``), either
declared in ``dependencies=[...]`` or as a parameter default.

Usage:
    API_SECRET_KEY=test .venv/bin/python scripts/check_route_permissions.py

Exit code 0 when every route is gated, 1 otherwise.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

os.environ.setdefault("API_SECRET_KEY", "test")

from fastapi.routing import APIRoute  # noqa: E402

from app.api.main import app  # noqa: E402

# Routes that are deliberately public: the root banner, the OpenAPI schema, the
# docs, and the token endpoint (a caller cannot present a token before it has
# one). Everything else must be gated.
PUBLIC_PATHS = {
    "/",
    "/openapi.json",
    "/docs",
    "/docs/oauth2-redirect",
    "/redoc",
    "/api/auth/token",
}


def _gate_names(route: APIRoute) -> list[str]:
    """Names of the ``require_*`` gates attached to ``route``."""
    names: list[str] = []
    for dep in route.dependant.dependencies:
        call = dep.call
        name = getattr(call, "__name__", "")
        if name.startswith("require_"):
            names.append(name)
    return names


def _iter_api_routes(routes):
    """
    Yields every route of the app, including the ones behind an included router.

    Recent FastAPI versions keep an included router as a single
    ``_IncludedRouter`` entry in ``app.routes`` and expose its real routes
    through ``effective_candidates()`` as ``_EffectiveRouteContext`` objects
    (which carry ``path``, ``methods`` and ``dependant`` like an ``APIRoute``).
    Walking ``app.routes`` alone therefore finds nothing and the check would pass
    vacuously — which is exactly the kind of false green this script exists to
    prevent.

    A router that includes another router (``app/api/production/router.py``
    includes seven sub-routers, ``recruitment.py`` five) nests one level deeper:
    its candidates are themselves ``_IncludedRouter`` objects, not routes. The
    walk therefore recurses into any candidate that is not a route but still
    exposes ``effective_candidates``. Without that recursion the production
    module (29 routes) and recruitment (41) were never examined, and the script
    reported "194 gated, 0 ungated" while 70 routes had never been looked at.
    """
    for route in routes:
        if isinstance(route, APIRoute):
            yield route
            continue
        effective = getattr(route, "effective_candidates", None)
        if callable(effective):
            for candidate in effective():
                if isinstance(candidate, APIRoute):
                    yield candidate
                    continue
                inner = getattr(candidate, "_effective_route", None)
                if isinstance(inner, APIRoute):
                    yield inner
                    continue
                # ``_EffectiveRouteContext``: same public surface we need.
                if hasattr(candidate, "dependant") and hasattr(candidate, "path"):
                    yield candidate
                    continue
                # A nested included router: descend into it.
                if callable(getattr(candidate, "effective_candidates", None)):
                    yield from _iter_api_routes([candidate])


def main() -> int:
    ungated: list[tuple[str, str]] = []
    gated = 0

    for route in _iter_api_routes(app.routes):
        if route.path in PUBLIC_PATHS:
            continue
        if _gate_names(route):
            gated += 1
        else:
            methods = ",".join(sorted(route.methods or []))
            ungated.append((methods, route.path))

    print(f"Gated routes:   {gated}")
    print(f"Ungated routes: {len(ungated)}")
    for methods, path in sorted(ungated, key=lambda item: item[1]):
        print(f"  MISSING GATE  {methods:12s} {path}")

    if ungated:
        print("\nFAIL: every business route must declare a permission gate.")
        return 1
    print("\nOK: every business route declares a permission gate.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
