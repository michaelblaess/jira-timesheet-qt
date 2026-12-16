"""Gemeinsame Spaltendefinition fuer Tabelle und Baum.

Beide Listenmodelle (flach und nach Tag gruppiert) zeigen genau die Spalten,
die in den Einstellungen unter "Spalten" als sichtbar markiert sind - in der
dort festgelegten Reihenfolge und mit der dort gewaehlten Bezeichnung. Damit
richtet sich die Anzeige nach derselben Konfiguration wie der Export.

Rendern und Sortieren jeder Zelle liegt hier zentral, damit Tabelle und Baum
identisch formatieren. Die Modelle halten nur noch die aktive Spaltenliste.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from jira_timesheet_qt.models.booking_category import BookingCategory, format_percent
from jira_timesheet_qt.models.export_column import (
    CATEGORY_KEY,
    DESCRIPTION_KEY,
    ExportColumn,
    columns_for,
    default_columns,
    default_label,
)
from jira_timesheet_qt.models.timesheet import WorklogEntry

# Spalten, die bei manuellen Eintraegen direkt in der Tabelle editierbar sind.
# Datum/Kunde bleiben dem vollen Erfassungsdialog vorbehalten (Datum wuerde den
# Eintrag zwischen Tagen/Gruppen verschieben).
EDITABLE_KEYS = (DESCRIPTION_KEY, "hours")

# Zahlenspalten mit Stunden. Sie tragen ihre eigene Bedeutung (Aufwand bzw. die
# Soll-Ist-Ampel der Tagessumme) und werden NICHT von der Markierungsfarbe
# manueller Eintraege eingefaerbt - sonst kollidiert Rot mit der gruenen Summe.
HOUR_KEYS = ("hours", "day_hours")

_WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")

# Kennfarbe einer Buchungsart ohne eigene Farbe. Bewusst weder Rot (Unter-Soll,
# manuelle Eintraege) noch Gruen (Ueber-Soll) - die stehen schon fuer etwas.
DEFAULT_CATEGORY_COLOR = "#2A9D8F"


@dataclass(frozen=True)
class _ColumnMeta:
    """Darstellungs-Vorgaben einer Spalte (unabhaengig von der Bezeichnung)."""

    numeric: bool
    width: int


# Vorgaben je Spaltenschluessel. Die Schluessel decken sich mit COLUMN_DEFAULTS
# aus export_column - die Bezeichnung kommt aus der Nutzer-Konfiguration.
_META: dict[str, _ColumnMeta] = {
    "week": _ColumnMeta(numeric=True, width=60),
    "weekday": _ColumnMeta(numeric=False, width=60),
    "date": _ColumnMeta(numeric=False, width=110),
    "ticket": _ColumnMeta(numeric=False, width=130),
    DESCRIPTION_KEY: _ColumnMeta(numeric=False, width=420),
    "customer": _ColumnMeta(numeric=False, width=160),
    CATEGORY_KEY: _ColumnMeta(numeric=False, width=150),
    "hours": _ColumnMeta(numeric=True, width=100),
    "day_hours": _ColumnMeta(numeric=True, width=130),
}


@dataclass(frozen=True)
class GridColumn:
    """Eine im Grid angezeigte Spalte."""

    key: str
    title: str
    numeric: bool
    width: int
    editable: bool
    stretch: bool


def build_columns(columns: list[ExportColumn], has_category: bool = False) -> list[GridColumn]:
    """Baut die sichtbaren Grid-Spalten aus der Spalten-Konfiguration.

    Args:
        columns:
            Die Spalten-Konfiguration aus den Einstellungen.
        has_category:
            True, wenn ein Eintrag eine Buchungsart traegt - nur dann erscheint
            die Spalte "Art".

    Returns:
        Die sichtbaren Spalten in konfigurierter Reihenfolge. Ist keine Spalte
        sichtbar, kommen die Standard-Spalten zurueck - eine Tabelle ganz ohne
        Spalten waere unbenutzbar.
    """
    shown = columns_for(columns, has_category)
    result = [_to_grid(column) for column in shown if column.visible and column.key in _META]
    if result:
        return result
    return [_to_grid(column) for column in columns_for(default_columns(), has_category)]


def _to_grid(column: ExportColumn) -> GridColumn:
    meta = _META[column.key]
    return GridColumn(
        key=column.key,
        title=column.label.strip() or default_label(column.key),
        numeric=meta.numeric,
        width=meta.width,
        editable=column.key in EDITABLE_KEYS,
        stretch=column.key == DESCRIPTION_KEY,
    )


def is_day_total_cell(key: str, is_group: bool) -> bool:
    """Zeigt die Zelle eine Tagessumme (fuer die Soll-Ist-Ampel)?

    Args:
        key:
            Spaltenschluessel der Zelle.
        is_group:
            True fuer eine Tages-Gruppenzeile des Baums, False fuer eine
            Eintragszeile (auch in der flachen Tabelle).

    Returns:
        True, wenn die Zelle die Tagessumme traegt - in Gruppenzeilen die
        Stunden- und die Tagessummen-Spalte, in Eintragszeilen nur die
        Tagessummen-Spalte (die Stunden-Spalte zeigt dort den Einzelwert).
    """
    if is_group:
        return key in ("hours", "day_hours")
    return key == "day_hours"


def _fmt_hours(hours: float) -> str:
    """Stunden mit deutschem Dezimalkomma, zwei Nachkommastellen."""
    return f"{hours:.2f}".replace(".", ",")


def category_tag(category: BookingCategory, booked: float) -> str:
    """Kennzeichen eines Eintrags mit Buchungsart, etwa "Rufbereitschaft (25 %, 8,00h)".

    Args:
        category: Die Buchungsart.
        booked: In Jira gebuchte Stunden des Eintrags.

    Returns:
        Name, Faktor und tatsaechliche Zeit.
    """
    hours = _fmt_hours(category.actual_hours(booked))
    return f"{category.label} ({format_percent(category.factor)} %, {hours}h)"


def display_value(
    entry: WorklogEntry,
    key: str,
    day_total: float,
    default_customer: str,
    categories: Mapping[str, BookingCategory] | None = None,
) -> str:
    """Formatiert die Zelle eines Eintrags fuer die Anzeige (deutsche Schreibweise).

    Args:
        entry:
            Der darzustellende Eintrag.
        key:
            Spaltenschluessel.
        day_total:
            Tagessumme des Eintrags (fuer die Spalte "Tagessumme").
        default_customer:
            Vorgabe-Kunde aus den Einstellungen (fuer Jira-Eintraege ohne Kunde).
        categories:
            Buchungsarten nach Schluessel, fuer Spalte "Art" und Kennzeichen.

    Returns:
        Der anzuzeigende Text, leer bei unbekanntem Schluessel.
    """
    category = (categories or {}).get(entry.category)
    if key == "week":
        return f"{entry.date.isocalendar().week:02d}"
    if key == "weekday":
        return _WEEKDAYS[entry.date.weekday()]
    if key == "date":
        return entry.date.strftime("%d.%m.%Y")
    if key == "ticket":
        return entry.ticket
    if key == DESCRIPTION_KEY:
        if category is None:
            return entry.summary
        tag = category_tag(category, entry.hours)
        return f"{tag}  {entry.summary}" if entry.summary else tag
    if key == "customer":
        return entry.customer or default_customer
    if key == CATEGORY_KEY:
        return category.label if category is not None else ""
    if key == "hours":
        return _fmt_hours(entry.hours)
    if key == "day_hours":
        return _fmt_hours(day_total)
    return ""


def sort_value(
    entry: WorklogEntry,
    key: str,
    day_total: float,
    default_customer: str,
    categories: Mapping[str, BookingCategory] | None = None,
) -> object:
    """Liefert den Rohwert einer Zelle - danach wird sortiert (nicht nach Anzeige)."""
    if key == "week":
        return entry.date.isocalendar().week
    if key == "weekday":
        return entry.date.weekday()
    if key == "date":
        return entry.date
    if key == "hours":
        return entry.hours
    if key == "day_hours":
        return day_total
    return display_value(entry, key, day_total, default_customer, categories).lower()


def group_display(key: str, day: date, entry_count: int, day_total: float) -> str:
    """Formatiert die Zelle einer Tages-Gruppenzeile im Baum.

    Datum, Tag und KW beschreiben den Tag; die Beschreibungs-Spalte traegt die
    Anzahl der Eintraege, die Stunden-Spalten die Tagessumme. Alles andere
    bleibt leer.
    """
    if key == "week":
        return f"{day.isocalendar().week:02d}"
    if key == "weekday":
        return _WEEKDAYS[day.weekday()]
    if key == "date":
        return day.strftime("%d.%m.%Y")
    if key == DESCRIPTION_KEY:
        return "1 Eintrag" if entry_count == 1 else f"{entry_count} Einträge"
    if key in ("hours", "day_hours"):
        return _fmt_hours(day_total)
    return ""


# Beschriftung der Planzeile und Pfeil vor der Tagessumme (wie in der TUI).
PLAN_LABEL = "Plan"
PLAN_ARROW = "→"


def plan_display(key: str, day: date, planned: float, projected: float, with_date: bool) -> str:
    """Formatiert die Zelle einer Planzeile (Planungsmodus).

    Args:
        key: Spaltenschluessel.
        day: Der geplante Tag.
        planned: Tagesplan in Stunden.
        projected: Gebucht plus offener Rest - steht in der Tagessumme.
        with_date: Datum, Tag und KW zeigen. Im Baum stehen sie schon in der Gruppenzeile.

    Returns:
        Der anzuzeigende Text.
    """
    if key in ("week", "weekday", "date"):
        return group_display(key, day, 0, 0.0) if with_date else ""
    if key == DESCRIPTION_KEY:
        return PLAN_LABEL
    if key == "hours":
        return _fmt_hours(planned)
    if key == "day_hours":
        return f"{PLAN_ARROW}{_fmt_hours(projected)}"
    return ""


def plan_sort(key: str, day: date, planned: float, projected: float) -> object:
    """Rohwert einer Planzeile zum Sortieren - dieselben Typen wie bei Eintraegen."""
    if key == "week":
        return day.isocalendar().week
    if key == "weekday":
        return day.weekday()
    if key == "date":
        return day
    if key == "hours":
        return planned
    if key == "day_hours":
        return projected
    return plan_display(key, day, planned, projected, True).lower()


def group_sort(key: str, day: date, day_total: float) -> object:
    """Rohwert einer Gruppenzeile zum Sortieren."""
    if key == "week":
        return day.isocalendar().week
    if key == "date":
        return day
    if key in ("hours", "day_hours"):
        return day_total
    return ""
