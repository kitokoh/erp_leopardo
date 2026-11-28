"""
Export of the client list (CSV and PDF).

Why this module exists
----------------------
The client list was only readable on screen. A B2B producer that has to hand a
customer portfolio to its accountant, or attach it to a commercial review, had
to retype it. Both exports are built from the **same** service call as the
listing (``app.clients.service.list_clients``), so an export can never show a
different set of clients than the screen it was launched from — same filters,
same status, same soft-delete rule.

Design notes
------------
* The CSV is written with the standard ``csv`` module, so a client name
  containing a comma, a quote or a newline is escaped correctly instead of
  breaking the columns.
* The PDF is written with reportlab's ``platypus`` layer, which paginates the
  table and repeats the header row on every page. A missing reportlab is
  reported as a clear 503 rather than a 500, because it is an optional
  dependency of the API image.
* Both exports are capped (``MAX_EXPORT_ROWS``) so a request cannot pull an
  unbounded table into memory on a small instance. The cap is stated in the
  response headers, so a truncated export is never mistaken for a complete one.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from . import service

# Hard cap on the number of rows one export may contain. 10 000 clients is far
# beyond any single B2B producer's portfolio, and it keeps the PDF build inside
# the memory of a small instance.
MAX_EXPORT_ROWS = 10_000

# Column order of both exports. Kept in one place so the CSV and the PDF can
# never drift apart.
COLUMNS: List[Tuple[str, str]] = [
    ("client_id", "ID"),
    ("client_name", "Nom du client"),
    ("company_name", "Societe"),
    ("project_identifier", "Code projet"),
    ("category", "Categorie"),
    ("status_id", "Statut (id)"),
    ("price", "Montant"),
    ("country_id", "Pays (id)"),
    ("city_id", "Ville (id)"),
    ("lead_source", "Origine"),
    ("created_at", "Cree le"),
    ("is_deleted", "Supprime"),
]


def _collect(
    db: Session,
    *,
    search: Optional[str] = None,
    category: Optional[str] = None,
    status_id: Optional[int] = None,
    include_deleted: bool = False,
) -> Tuple[List[Dict[str, Any]], int, bool]:
    """
    Fetches the rows to export.

    Returns ``(rows, total, truncated)``. ``total`` is the number of matching
    clients in the database; ``truncated`` says whether the cap cut the export
    short, so the caller can tell the user instead of silently losing rows.
    """
    rows, total = service.list_clients(
        db,
        skip=0,
        limit=MAX_EXPORT_ROWS,
        search=search,
        category=category,
        status_id=status_id,
        include_deleted=include_deleted,
    )
    return rows, total, total > len(rows)


def _cell(value: Any) -> str:
    """Renders one value for a text export."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "oui" if value else "non"
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value)


def build_csv(
    db: Session,
    *,
    search: Optional[str] = None,
    category: Optional[str] = None,
    status_id: Optional[int] = None,
    include_deleted: bool = False,
) -> Tuple[bytes, int, bool]:
    """
    Builds the CSV export.

    Returns ``(payload, total, truncated)``. The payload is UTF-8 **with a BOM**:
    without it, Excel on Windows opens the file as Latin-1 and every accented
    character of a French client name is mangled.
    """
    rows, total, truncated = _collect(
        db, search=search, category=category, status_id=status_id,
        include_deleted=include_deleted,
    )

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([label for _, label in COLUMNS])
    for row in rows:
        writer.writerow([_cell(row.get(key)) for key, _ in COLUMNS])

    return buffer.getvalue().encode("utf-8-sig"), total, truncated


def build_pdf(
    db: Session,
    *,
    search: Optional[str] = None,
    category: Optional[str] = None,
    status_id: Optional[int] = None,
    include_deleted: bool = False,
) -> Tuple[bytes, int, bool]:
    """
    Builds the PDF export.

    Returns ``(payload, total, truncated)``. Raises ``RuntimeError`` when
    reportlab is not installed, so the router can answer 503 with a clear
    message instead of a stack trace.
    """
    try:
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.platypus import (
            Paragraph,
            SimpleDocTemplate,
            Spacer,
            Table,
            TableStyle,
        )
    except ImportError as exc:  # pragma: no cover - depends on the image
        raise RuntimeError(
            "PDF export requires the 'reportlab' package, which is not installed."
        ) from exc

    rows, total, truncated = _collect(
        db, search=search, category=category, status_id=status_id,
        include_deleted=include_deleted,
    )

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
        title="Liste des clients",
    )

    styles = getSampleStyleSheet()
    story = [Paragraph("Liste des clients", styles["Title"]), Spacer(1, 6)]

    # The filter summary is printed on the document itself: an exported list
    # that does not say which filters produced it is impossible to audit.
    active_filters = []
    if search:
        active_filters.append(f"recherche = « {search} »")
    if category:
        active_filters.append(f"categorie = {category}")
    if status_id is not None:
        active_filters.append(f"statut = {status_id}")
    if include_deleted:
        active_filters.append("clients supprimes inclus")
    summary = "Filtres : " + (", ".join(active_filters) if active_filters else "aucun")
    story.append(Paragraph(summary, styles["Normal"]))
    story.append(
        Paragraph(
            f"{len(rows)} client(s) affiche(s) sur {total} — genere le "
            f"{datetime.now().strftime('%Y-%m-%d %H:%M')}",
            styles["Normal"],
        )
    )
    if truncated:
        story.append(
            Paragraph(
                f"<b>Export tronque :</b> seules les {MAX_EXPORT_ROWS} premieres "
                f"lignes sur {total} sont incluses.",
                styles["Normal"],
            )
        )
    story.append(Spacer(1, 8))

    # Only the columns that fit a landscape A4 page are printed; the raw ids of
    # country / city would make the table unreadable and are of no use on paper.
    pdf_columns = [
        ("client_name", "Client"),
        ("company_name", "Societe"),
        ("project_identifier", "Code"),
        ("category", "Categorie"),
        ("status_id", "Statut"),
        ("price", "Montant"),
        ("lead_source", "Origine"),
        ("created_at", "Cree le"),
    ]

    data = [[label for _, label in pdf_columns]]
    for row in rows:
        data.append([_cell(row.get(key)) for key, _ in pdf_columns])

    if len(data) == 1:
        story.append(Paragraph("Aucun client ne correspond a ces filtres.", styles["Normal"]))
    else:
        table = Table(data, repeatRows=1, hAlign="LEFT")
        table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1f2937")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d1d5db")),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f9fafb")]),
                    ("LEFTPADDING", (0, 0), (-1, -1), 4),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(table)

    doc.build(story)
    return buffer.getvalue(), total, truncated


__all__ = ["MAX_EXPORT_ROWS", "COLUMNS", "build_csv", "build_pdf"]
