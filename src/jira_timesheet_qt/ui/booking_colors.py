"""Kennfarbe einer Buchungsart als QColor - fuer Tabelle, Baum, Kalender und Jahr."""

from __future__ import annotations

from PySide6.QtGui import QColor

from jira_timesheet_qt.models.booking_category import BookingCategory
from jira_timesheet_qt.ui.grid_columns import DEFAULT_CATEGORY_COLOR


def category_qcolor(category: BookingCategory) -> QColor:
    """Kennfarbe einer Buchungsart.

    Args:
        category: Die Buchungsart.

    Returns:
        Die eigene Farbe der Art, sonst die Vorgabe. Eine ungueltige Angabe in
        den Einstellungen faellt ebenfalls auf die Vorgabe zurueck.
    """
    if category.color:
        color = QColor(f"#{category.color.lstrip('#')}")
        if color.isValid():
            return color
    return QColor(DEFAULT_CATEGORY_COLOR)


def compact_hours(value: float) -> str:
    """Stunden ohne ueberfluessige Nachkommastellen fuer enge Flaechen (8 -> "8h", 12.5 -> "12,5h")."""
    return f"{round(value, 2):g}h".replace(".", ",")
