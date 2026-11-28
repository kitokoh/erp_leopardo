"""
Cross-cutting security concerns (module access policies).

This package ``__init__`` deliberately imports nothing: importing
``app.security.policies`` (the pure-Python policy layer) must not drag in
FastAPI or the API authentication module, otherwise a domain module such as
``app.production.permissions`` would need ``API_SECRET_KEY`` just to read a
role set.

Import the submodule you need:

    from app.security.policies import MODULE_POLICIES      # domain, no FastAPI
    from app.security.access import require_module_write  # HTTP dependencies
"""
