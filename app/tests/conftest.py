"""
Collection rules for the test suite.

The suite mixes two families of tests:

* **headless** — the DB layer, the API, the CRUDs. These must run everywhere,
  including CI and this sandbox, which has no display.
* **desktop GUI** — PyQt5 widgets, dialogs, the settings page. These import
  ``PyQt5`` (and, for the voice handler, ``sounddevice``) at module scope, so
  without those packages pytest cannot even *collect* them: it aborts the whole
  run with ``Interrupted: N errors during collection`` and not a single test is
  executed.

That is why ``pytest app/tests`` used to be unusable: 14 modules that a
display-less environment can never run were preventing the other ~660 tests from
running at all.

This conftest ignores a GUI module **only when its dependency is genuinely
missing**. On a developer machine with PyQt5 installed, every one of them is
still collected and run, so nothing is hidden where it can actually work.

The ``gui`` marker is also registered here, so a GUI test can be selected
deliberately (``pytest -m gui``) or excluded explicitly.
"""

import importlib.util

import pytest


def _has(module_name: str) -> bool:
    """True when ``module_name`` can be imported."""
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):  # pragma: no cover - broken install
        return False


_HAS_PYQT = _has("PyQt5")
_HAS_SOUNDDEVICE = _has("sounddevice")

# Tests driven by Qt widgets: they cannot run without PyQt5. Listed explicitly
# rather than by pattern so a new GUI test is a deliberate addition here.
_GUI_TESTS = [
    "Installsweb/test_installmodules.py",
    "botpress_integration/test_ui_components.py",
    "dialogs/test_create_document_dialog.py",
    "dialogs/test_send_email_dialog.py",
    "test_auth.py",
    "test_carrier_email.py",
    "test_client_interactions.py",
    "test_client_widget.py",
    "test_notifications.py",
    "test_settings_page.py",
    "test_statistics_add_client_dialog.py",
    "widgets/test_client_widget.py",
    "test_db_context.py",
    "test_invoice_generation_logic.py",
    "test_proforma_invoice_utils.py",
    "test_settings_page_data_management.py",
    "utils/test_invoice_generation_utils.py",
]

# Tests that need a real audio device.
_AUDIO_TESTS = [
    "security_module/os_handlers/test_local_voice_handler.py",
]

collect_ignore = []
if not _HAS_PYQT:
    collect_ignore.extend(_GUI_TESTS)
if not _HAS_SOUNDDEVICE:
    collect_ignore.extend(_AUDIO_TESTS)


def pytest_configure(config):
    """Registers the markers used by the suite, so `-m` works without warnings."""
    config.addinivalue_line(
        "markers",
        "gui: test that requires PyQt5 (not collected automatically when it is absent)",
    )
    config.addinivalue_line(
        "markers",
        "audio: test that requires a real audio device",
    )


def pytest_report_header(config):
    """States plainly which families were left out, so nothing silently vanishes."""
    lines = []
    if not _HAS_PYQT:
        lines.append(
            f"pytest: PyQt5 not installed -> {len(_GUI_TESTS)} GUI test module(s) not collected"
        )
    if not _HAS_SOUNDDEVICE:
        lines.append(
            f"pytest: sounddevice not installed -> {len(_AUDIO_TESTS)} audio test module(s) not collected"
        )
    return lines
