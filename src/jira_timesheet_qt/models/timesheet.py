"""Domain Models fuer Stundenzettel-Daten."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass
class WorklogEntry:
    """Einzelner Worklog-Eintrag aus Jira."""

    date: date
    ticket: str
    summary: str
    author: str
    budget: str
    hours: float
    status: str = ""
    issuetype: str = ""
    epic: str = ""
    components: str = ""
    labels: str = ""
    priority: str = ""
    resolution: str = ""
    assignee: str = ""
    created: str = ""
    updated: str = ""
    total_logged: str = ""
    # Manuell im Tool erfasst statt aus Jira geholt. Wird NICHT im Jira-Cache
    # abgelegt - die Quelle ist die SQLite-Tabelle manual_entries.
    manual: bool = False
    # Id des zugehoerigen Datensatzes in manual_entries; 0 bei Jira-Eintraegen.
    manual_id: int = 0
    # Kunde/Kostenstelle. Bei Jira-Eintraegen leer; die Exporte fallen dann
    # auf die Einstellung default_customer zurueck.
    customer: str = ""
    # Schluessel der Buchungsart (Rufbereitschaft, Notfalleinsatz), leer =
    # normale Arbeit. Wird nach dem Laden aus der Ticket-Zuordnung gesetzt
    # (services.booking) und NICHT im Jira-Cache abgelegt.
    category: str = ""


@dataclass
class TimesheetDay:
    """Alle Worklogs eines Tages mit Tagessumme."""

    date: date
    entries: list[WorklogEntry] = field(default_factory=list)

    @property
    def total_hours(self) -> float:
        """Summe aller Stunden des Tages."""
        return sum(entry.hours for entry in self.entries)

    @property
    def work_hours(self) -> float:
        """Stunden normaler Arbeit, ohne Eintraege mit eigener Buchungsart."""
        return sum(entry.hours for entry in self.entries if not entry.category)

    @property
    def has_work(self) -> bool:
        """True, wenn an diesem Tag normale Arbeit gebucht ist."""
        return any(not entry.category for entry in self.entries)


@dataclass
class Timesheet:
    """Kompletter Stundenzettel fuer einen Zeitraum."""

    developer: str
    email: str
    date_from: date
    date_to: date
    days: list[TimesheetDay] = field(default_factory=list)

    @property
    def total_hours(self) -> float:
        """Gesamtstunden ueber alle Tage."""
        return sum(day.total_hours for day in self.days)

    @property
    def work_hours(self) -> float:
        """Stunden normaler Arbeit ueber alle Tage, ohne Buchungsarten."""
        return sum(day.work_hours for day in self.days)

    @property
    def has_category(self) -> bool:
        """True, wenn mindestens ein Eintrag eine Buchungsart (Rufbereitschaft usw.) traegt."""
        return any(entry.category for day in self.days for entry in day.entries)

    @property
    def work_days(self) -> int:
        """Anzahl Tage mit normaler Arbeit."""
        return sum(1 for day in self.days if day.has_work)

    @property
    def average_work_hours(self) -> float:
        """Durchschnittliche Stunden normaler Arbeit je Arbeitstag."""
        return self.work_hours / self.work_days if self.work_days else 0.0

    @property
    def working_days(self) -> int:
        """Anzahl Tage mit mindestens einem Eintrag."""
        return len(self.days)

    @property
    def average_hours(self) -> float:
        """Durchschnittliche Stunden pro Arbeitstag."""
        if self.working_days == 0:
            return 0.0
        return self.total_hours / self.working_days

    @property
    def all_entries(self) -> list[WorklogEntry]:
        """Alle Eintraege flach als Liste."""
        result: list[WorklogEntry] = []
        for day in self.days:
            result.extend(day.entries)
        return result
