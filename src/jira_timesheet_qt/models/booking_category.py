"""Buchungsarten mit eigenem Faktor auf den Stundensatz.

Normale Arbeit wird zum Stundensatz abgerechnet. Daneben gibt es Arten, die
aus einem anderen Topf bezahlt werden und getrennt ausgewiesen werden sollen:
Rufbereitschaft (nur ein Anteil des Satzes) oder Notfalleinsatz (ein
Vielfaches). Welches Ticket zu welcher Art gehoert, steht in den Einstellungen.

Fuer jede Art muss feststehen, was in Jira gebucht wird:

- ``BILLABLE``: Jira enthaelt schon die umgerechneten Stunden zum Normalsatz.
  Bei einer Rufbereitschaft zu 25 % stehen fuer einen Tag Verfuegbarkeit also
  2 h in Jira. Die tatsaechliche Zeit ist gebucht / Faktor, der Betrag
  gebucht x Satz.
- ``ACTUAL``: Jira enthaelt die tatsaechliche Zeit. Der Betrag ist
  gebucht x Satz x Faktor.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class JiraHours(StrEnum):
    """Was die in Jira gebuchten Stunden einer Buchungsart bedeuten."""

    BILLABLE = "billable"
    ACTUAL = "actual"


# Feste Schluessel der mitgelieferten Arten. Sie stehen in settings.json und
# in der Ticket-Zuordnung, deshalb nur hier als Literal.
STANDBY_KEY = "standby"
EMERGENCY_KEY = "emergency"


@dataclass(frozen=True)
class BookingCategory:
    """Eine Buchungsart.

    Attributes:
        key: Fester Name, auf den die Ticket-Zuordnung verweist.
        label: Anzeigename, vom Anwender aenderbar.
        factor: Faktor auf den Stundensatz (0,25 = ein Viertel, 2,0 = doppelt).
        jira_hours: Was die gebuchten Stunden in Jira bedeuten.
        color: Kennfarbe als Hex ohne Raute, leer = Farbe aus dem Theme.
    """

    key: str
    label: str
    factor: float
    jira_hours: JiraHours = JiraHours.ACTUAL
    color: str = ""

    def actual_hours(self, booked: float) -> float:
        """Tatsaechliche Zeit zu den gebuchten Stunden.

        Args:
            booked: In Jira gebuchte Stunden.

        Returns:
            Bei ``BILLABLE`` gebucht / Faktor, sonst die gebuchten Stunden.
        """
        if self.jira_hours is JiraHours.BILLABLE and self.factor > 0:
            return booked / self.factor
        return booked

    def billable_hours(self, booked: float) -> float:
        """Abrechnungsstunden zum Normalsatz.

        Args:
            booked: In Jira gebuchte Stunden.

        Returns:
            Bei ``BILLABLE`` die gebuchten Stunden, sonst gebucht x Faktor.
        """
        if self.jira_hours is JiraHours.BILLABLE:
            return booked
        return booked * self.factor

    def amount(self, booked: float, hourly_rate: float) -> float:
        """Nettobetrag der gebuchten Stunden.

        Args:
            booked: In Jira gebuchte Stunden.
            hourly_rate: Normaler Stundensatz.

        Returns:
            Abrechnungsstunden x Stundensatz.
        """
        return self.billable_hours(booked) * hourly_rate

    def amount_for_actual(self, actual: float, hourly_rate: float) -> float:
        """Betrag fuer eine tatsaechliche Zeit, etwa eine geplante Verfuegbarkeit.

        Gilt fuer beide Lesarten von ``jira_hours``: tatsaechliche Zeit x Faktor
        ergibt die Abrechnungsstunden zum Normalsatz.

        Args:
            actual: Tatsaechliche Zeit in Stunden.
            hourly_rate: Normaler Stundensatz.

        Returns:
            Nettobetrag.
        """
        return actual * self.factor * hourly_rate

    def to_dict(self) -> dict[str, object]:
        """Serialisiert die Buchungsart fuer settings.json."""
        return {
            "key": self.key,
            "label": self.label,
            "factor": self.factor,
            "jira_hours": str(self.jira_hours),
            "color": self.color,
        }


def format_percent(factor: float) -> str:
    """Faktor als Prozentzahl ohne ueberfluessige Nachkommastellen (0.25 -> "25", 0.125 -> "12,5")."""
    percent = round(factor * 100, 2)
    return f"{percent:g}".replace(".", ",")


def default_categories() -> list[BookingCategory]:
    """Liefert die mitgelieferten Buchungsarten.

    Beim Notfalleinsatz ist offen, ob der Auftraggeber die tatsaechliche oder
    die umgerechnete Zeit in Jira erwartet. Vorgabe ist die tatsaechliche.
    """
    return [
        BookingCategory(STANDBY_KEY, "Rufbereitschaft", 0.25, JiraHours.BILLABLE),
        BookingCategory(EMERGENCY_KEY, "Notfalleinsatz", 2.0, JiraHours.ACTUAL),
    ]


def _parse_factor(raw: object) -> float | None:
    """Liest einen Faktor, None bei ungueltigem oder nicht positivem Wert."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
        return None
    try:
        value = float(str(raw).replace(",", "."))
    except ValueError:
        return None
    return value if value > 0 else None


def _parse_jira_hours(raw: object) -> JiraHours:
    """Liest die Bedeutung der Jira-Stunden, unbekannt = ``ACTUAL``."""
    text = str(raw or "").strip().lower()
    for option in JiraHours:
        if text == option.value:
            return option
    return JiraHours.ACTUAL


def parse_categories(raw: object) -> list[BookingCategory]:
    """Liest die Buchungsarten defensiv aus dem JSON.

    Fehlt der Eintrag ganz, gelten die mitgelieferten Arten. Eine leere Liste
    bleibt leer - dann hat der Anwender alle Arten bewusst entfernt.
    Eintraege ohne Schluessel, mit doppeltem Schluessel oder mit ungueltigem
    Faktor werden verworfen.

    Args:
        raw: Wert aus settings.json.

    Returns:
        Gueltige Buchungsarten in gespeicherter Reihenfolge.
    """
    if not isinstance(raw, list):
        return default_categories()
    result: list[BookingCategory] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key", "")).strip().lower()
        factor = _parse_factor(item.get("factor"))
        if not key or key in seen or factor is None:
            continue
        seen.add(key)
        result.append(
            BookingCategory(
                key=key,
                label=str(item.get("label", "")).strip() or key,
                factor=factor,
                jira_hours=_parse_jira_hours(item.get("jira_hours")),
                color=str(item.get("color", "") or "").strip(),
            )
        )
    return result


def normalize_ticket(ticket: str) -> str:
    """Einheitliche Schreibweise eines Ticketschluessels fuer die Zuordnung."""
    return ticket.strip().upper()


def parse_ticket_categories(raw: object) -> dict[str, str]:
    """Liest die Zuordnung Ticket -> Buchungsart defensiv aus dem JSON.

    Args:
        raw: Wert aus settings.json.

    Returns:
        Ticketschluessel in Grossschreibung auf den Schluessel der Art.
    """
    if not isinstance(raw, dict):
        return {}
    result: dict[str, str] = {}
    for ticket, key in raw.items():
        ticket_text = normalize_ticket(str(ticket))
        key_text = str(key or "").strip().lower()
        if ticket_text and key_text:
            result[ticket_text] = key_text
    return result
