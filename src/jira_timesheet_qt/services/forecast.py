"""Planungsmodus: Tages-Forecast als reine Anzeige.

Der Forecast wird nie gespeichert - weder in Jira noch im Cache. Er lebt nur in
der laufenden Sitzung und zeigt, wie viele Stunden bis zu einem Stichtag noch
dazukommen wuerden.

Zwei Groessen, die man nicht verwechseln darf:

- der **Tagesplan** (8 h am Montag) - das zeigt die Kachel,
- der **offene Rest** (8 h minus die schon gebuchten 0,75 h) - nur der zaehlt
  in Summen, sonst waeren die gebuchten Stunden doppelt drin.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class BookingPlan:
    """Zusaetzlich geplante Buchungsart, etwa eine Rufbereitschaft.

    Anders als die Arbeitsplanung zaehlt sie jeden Kalendertag - eine
    Rufbereitschaft liegt gerade an Wochenenden und Feiertagen.

    Attributes:
        category: Schluessel der Buchungsart.
        start: Erster Tag.
        end: Letzter Tag (einschliesslich).
        hours_per_day: Tatsaechliche Zeit je Tag (Verfuegbarkeit).
    """

    category: str
    start: date
    end: date
    hours_per_day: float


@dataclass(frozen=True)
class ForecastPlan:
    """Eingaben des Planungsdialogs.

    Attributes:
        start: Erster geplanter Tag.
        end: Letzter geplanter Tag (einschliesslich).
        hours_per_day: Geplante Stunden je Arbeitstag.
        last_day_hours: Abweichende Stunden am letzten Tag, None = wie alle anderen.
        booking: Zusaetzlich geplante Buchungsart, None = keine.
    """

    start: date
    end: date
    hours_per_day: float
    last_day_hours: float | None = None
    booking: BookingPlan | None = None


def build_forecast(plan: ForecastPlan, is_workday: Callable[[date], bool], today: date) -> dict[date, float]:
    """Berechnet den Tagesplan.

    Tage vor ``today`` bekommen keinen Forecast - dort zaehlt nur, was gebucht
    ist. Wochenenden und Feiertage fallen ueber ``is_workday`` heraus.

    Args:
        plan: Zeitraum und Stunden je Tag.
        is_workday: Liefert False fuer Wochenenden und Feiertage.
        today: Stichtag fuer "Vergangenheit".

    Returns:
        Geplante Stunden je Tag.
    """
    forecast: dict[date, float] = {}
    current = max(plan.start, today)
    while current <= plan.end:
        if is_workday(current):
            hours = plan.hours_per_day
            if current == plan.end and plan.last_day_hours is not None:
                hours = plan.last_day_hours
            forecast[current] = hours
        current += timedelta(days=1)
    return forecast


def build_booking_forecast(plan: BookingPlan, today: date) -> dict[date, float]:
    """Tagesplan einer Buchungsart: jeder Kalendertag ab heute.

    Args:
        plan: Zeitraum und Verfuegbarkeit je Tag.
        today: Stichtag fuer "Vergangenheit".

    Returns:
        Geplante tatsaechliche Zeit je Tag.
    """
    forecast: dict[date, float] = {}
    current = max(plan.start, today)
    while current <= plan.end:
        forecast[current] = plan.hours_per_day
        current += timedelta(days=1)
    return forecast


def open_rest(planned: float, booked: float) -> float:
    """Offener Rest eines Tages: Plan minus Gebuchtes, nie negativ."""
    return max(0.0, round(planned - booked, 2))


def total_rest(forecast: Mapping[date, float], booked: Mapping[date, float]) -> float:
    """Summe der offenen Reste über den ganzen Planungszeitraum.

    Args:
        forecast: Tagesplan aus ``build_forecast``.
        booked: Gebuchte Stunden je Tag.

    Returns:
        Stunden, die zu den gebuchten noch dazukommen.
    """
    return round(sum(open_rest(hours, booked.get(d, 0.0)) for d, hours in forecast.items()), 2)


def rest_in_month(
    forecast: Mapping[date, float],
    booked: Mapping[date, float],
    year: int,
    month: int,
) -> float:
    """Summe der offenen Reste eines Monats.

    Args:
        forecast: Tagesplan aus ``build_forecast``.
        booked: Gebuchte Stunden je Tag.
        year: Jahr des Monats.
        month: Monat.

    Returns:
        Stunden, die zu den gebuchten noch dazukommen.
    """
    return round(
        sum(
            open_rest(hours, booked.get(d, 0.0)) for d, hours in forecast.items() if d.year == year and d.month == month
        ),
        2,
    )
