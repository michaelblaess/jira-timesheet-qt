"""Aufteilung eines Stundenzettels nach Buchungsarten.

Normale Arbeit bleibt, wie sie ist. Eintraege auf Tickets mit eigener
Buchungsart werden herausgerechnet und je Art summiert, damit Soll/Ist,
Mehrarbeit und Jahreskontingent nur die normale Arbeit sehen.

Zwei Schritte, bewusst getrennt:

1. ``BookingResolver.assign`` traegt die Art in ``WorklogEntry.category`` ein,
   gleich nach dem Laden und solange die echten Ticketnummern noch da sind.
   Der Screenshot-Modus ersetzt sie spaeter - die Art reist im Feld mit.
2. ``summarize`` rechnet nur noch aus diesem Feld.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from jira_timesheet_qt.models.booking_category import BookingCategory, normalize_ticket
from jira_timesheet_qt.models.timesheet import TimesheetDay, WorklogEntry


@dataclass(frozen=True)
class CategoryTotal:
    """Summen einer Buchungsart.

    Attributes:
        category: Die Buchungsart.
        days: Anzahl Tage mit mindestens einem Eintrag dieser Art.
        booked: In Jira gebuchte Stunden.
        actual: Tatsaechliche Zeit (Verfuegbarkeit bzw. Einsatz).
        billable: Abrechnungsstunden zum Normalsatz.
        amount: Nettobetrag.
    """

    category: BookingCategory
    days: int
    booked: float
    actual: float
    billable: float
    amount: float


@dataclass(frozen=True)
class BookingSplit:
    """Ergebnis der Aufteilung.

    Attributes:
        work_hours: Stunden normaler Arbeit.
        work_amount: Nettobetrag der normalen Arbeit.
        totals: Summen je Buchungsart, in der Reihenfolge der Einstellungen,
            nur Arten mit Eintraegen.
    """

    work_hours: float
    work_amount: float
    totals: tuple[CategoryTotal, ...]

    @property
    def special_amount(self) -> float:
        """Betrag aller Buchungsarten ausser normaler Arbeit."""
        return round(sum(total.amount for total in self.totals), 2)

    @property
    def billable_hours(self) -> float:
        """Abrechnungsstunden ueber alle Toepfe: Arbeit plus Buchungsarten."""
        return round(self.work_hours + sum(total.billable for total in self.totals), 2)

    @property
    def total_amount(self) -> float:
        """Nettobetrag ueber alle Toepfe."""
        return round(self.work_amount + self.special_amount, 2)


def summarize(days: Iterable[TimesheetDay], categories: Sequence[BookingCategory], hourly_rate: float) -> BookingSplit:
    """Summiert Tage nach dem Feld ``category`` der Eintraege.

    Ein Eintrag, dessen Art es nicht (mehr) gibt, zaehlt als Arbeit.

    Args:
        days: Tage des Stundenzettels, mit eingetragener Buchungsart.
        categories: Bekannte Buchungsarten.
        hourly_rate: Normaler Stundensatz.

    Returns:
        Arbeitsstunden und Summen je Art.
    """
    by_key = {category.key: category for category in categories}
    work = 0.0
    booked: dict[str, float] = {}
    day_sets: dict[str, set[date]] = {}
    for day in days:
        for entry in day.entries:
            if entry.category not in by_key:
                work += entry.hours
                continue
            booked[entry.category] = booked.get(entry.category, 0.0) + entry.hours
            day_sets.setdefault(entry.category, set()).add(day.date)

    totals = tuple(
        CategoryTotal(
            category=category,
            days=len(day_sets[category.key]),
            booked=round(booked[category.key], 2),
            actual=round(category.actual_hours(booked[category.key]), 2),
            billable=round(category.billable_hours(booked[category.key]), 2),
            amount=round(category.amount(booked[category.key], hourly_rate), 2),
        )
        for category in categories
        if category.key in booked
    )
    return BookingSplit(work_hours=round(work, 2), work_amount=round(work * hourly_rate, 2), totals=totals)


def group_by_day(entries: Iterable[WorklogEntry]) -> list[TimesheetDay]:
    """Gruppiert Eintraege nach Datum, aufsteigend sortiert."""
    by_date: dict[date, list[WorklogEntry]] = {}
    for entry in entries:
        by_date.setdefault(entry.date, []).append(entry)
    return [TimesheetDay(day, by_date[day]) for day in sorted(by_date)]


def merge_totals(groups: Iterable[Iterable[CategoryTotal]]) -> list[CategoryTotal]:
    """Fasst Summen derselben Buchungsart zusammen, etwa ueber die Monate eines Jahres.

    Args:
        groups: Summen je Zeitraum.

    Returns:
        Eine Summe je Art, in der Reihenfolge des ersten Auftretens.
    """
    merged: dict[str, CategoryTotal] = {}
    for group in groups:
        for total in group:
            known = merged.get(total.category.key)
            if known is None:
                merged[total.category.key] = total
                continue
            merged[total.category.key] = CategoryTotal(
                category=known.category,
                days=known.days + total.days,
                booked=round(known.booked + total.booked, 2),
                actual=round(known.actual + total.actual, 2),
                billable=round(known.billable + total.billable, 2),
                amount=round(known.amount + total.amount, 2),
            )
    return list(merged.values())


class BookingResolver:
    """Ordnet Eintraege ihrer Buchungsart zu.

    Args:
        categories: Bekannte Buchungsarten.
        ticket_categories: Ticketschluessel auf den Schluessel der Art.
    """

    def __init__(self, categories: Sequence[BookingCategory], ticket_categories: Mapping[str, str]) -> None:
        self._categories = list(categories)
        self._by_key = {category.key: category for category in categories}
        self._by_ticket = {normalize_ticket(ticket): key for ticket, key in ticket_categories.items()}

    @property
    def categories(self) -> list[BookingCategory]:
        """Die bekannten Buchungsarten in Reihenfolge der Einstellungen."""
        return list(self._categories)

    def category_for(self, entry: WorklogEntry) -> BookingCategory | None:
        """Buchungsart eines Eintrags laut Ticket-Zuordnung.

        Args:
            entry: Worklog-Eintrag.

        Returns:
            Die Art, oder None fuer normale Arbeit. Verweist die Zuordnung auf
            eine Art, die es nicht mehr gibt, zaehlt der Eintrag als Arbeit -
            siehe ``unknown_assignments``.
        """
        key = self._by_ticket.get(normalize_ticket(entry.ticket))
        return self._by_key.get(key) if key else None

    def unknown_assignments(self) -> dict[str, str]:
        """Zuordnungen, deren Buchungsart nicht (mehr) existiert."""
        return {ticket: key for ticket, key in self._by_ticket.items() if key not in self._by_key}

    def assign_entries(self, entries: Iterable[WorklogEntry]) -> None:
        """Wie ``assign``, fuer eine flache Liste von Eintraegen (Jahresansicht)."""
        self.assign([TimesheetDay(date.min, list(entries))])

    def split_entries(self, entries: Sequence[WorklogEntry], hourly_rate: float) -> BookingSplit:
        """Ordnet eine flache Liste zu und summiert sie, Tage nach Datum gezaehlt.

        Args:
            entries: Eintraege eines Zeitraums, werden veraendert.
            hourly_rate: Normaler Stundensatz.

        Returns:
            Arbeitsstunden und Summen je Art.
        """
        self.assign_entries(entries)
        return summarize(group_by_day(entries), self._categories, hourly_rate)

    def assign(self, days: Iterable[TimesheetDay]) -> None:
        """Traegt die Buchungsart in jeden Eintrag ein (``entry.category``).

        Jira-Eintraege bekommen die Art aus der Ticket-Zuordnung. Manuelle
        Eintraege behalten ihre eigene, solange es die Art noch gibt.

        Args:
            days: Tage des Stundenzettels, werden veraendert.
        """
        for day in days:
            for entry in day.entries:
                if entry.manual and entry.category in self._by_key:
                    continue
                category = self.category_for(entry)
                entry.category = category.key if category is not None else ""

    def split(self, days: Sequence[TimesheetDay], hourly_rate: float) -> BookingSplit:
        """Ordnet zu und summiert in einem Schritt.

        Args:
            days: Tage des Stundenzettels, werden durch ``assign`` veraendert.
            hourly_rate: Normaler Stundensatz.

        Returns:
            Arbeitsstunden und Summen je Art.
        """
        self.assign(days)
        return summarize(days, self._categories, hourly_rate)
