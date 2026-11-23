# This file makes the 'utils' directory a Python package.

# Import functions from auth.py to make them accessible
# directly from the 'utils' package.
# NOTE: app.utils.auth is pure-Python (no GUI dependency) and is required by the
# API layer (app.db.cruds.users.users_crud imports hash_password/verify_password).
from .auth import hash_password, verify_password

# The remaining helpers depend on PyQt5 (desktop GUI). They are imported
# defensively so that headless consumers (the FastAPI server, CLI tools, tests)
# can import `app.utils` without a Qt installation. When PyQt5 is available the
# names are exported exactly as before, so GUI behaviour is unchanged.
try:
    from .docx import populate_docx_template
except Exception:  # pragma: no cover - GUI-only dependency
    populate_docx_template = None

try:
    from .config import (
        get_config_dir,
        get_config_file_path,
        load_config,
        save_config,
        is_first_launch,
        mark_initial_setup_complete,
    )
except Exception:  # pragma: no cover - GUI-only dependency
    get_config_dir = get_config_file_path = None
    load_config = save_config = None
    is_first_launch = mark_initial_setup_complete = None

try:
    from .pdf import generate_pdf_for_document
except Exception:  # pragma: no cover - GUI-only dependency
    generate_pdf_for_document = None

# Make them available for wildcard import if desired, though explicit is better.
__all__ = [
    'hash_password', 'verify_password',
    'populate_docx_template',
    'get_config_dir', 'get_config_file_path', 'load_config', 'save_config',
    'is_first_launch', 'mark_initial_setup_complete',
    'generate_pdf_for_document'
]
