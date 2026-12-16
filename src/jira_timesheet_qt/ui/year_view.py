"""Jahresansicht: zwoelf Monatskacheln mit Summen und Auslastung.

In der TUI war das ein eigener Vollbild-Dialog, weil nichts anderes danebenpasste.
Hier ist es eine Ansicht wie jede andere - der Wechsel kostet einen Klick, und
die Auswahl eines Monats fuehrt direkt in die Liste.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QWidget

from jira_timesheet_qt.models.timesheet import WorklogEntry
from jira_timesheet_qt.services.booking import CategoryTotal, merge_totals
from jira_timesheet_qt.services.holiday_service import HolidayService
from jira_timesheet_qt.ui.booking_colors import category_qcolor, compact_hours
from jira_timesheet_qt.ui.calendar_view import paint_hours_bar
from jira_timesheet_qt.ui.theme import Mode, Palette, palette_for

_MONTHS = (
    "Januar",
    "Februar",
    "März",
    "April",
    "Mai",
    "Juni",
    "Juli",
    "August",
    "September",
    "Oktober",
    "November",
    "Dezember",
)


def scaled_font(base: QFont, delta: int = 0, bold: bool = False) -> QFont:
    """Liefert eine Schrift mit veraenderter Groesse.

    Das Stylesheet setzt die Groesse in Pixeln. Dann ist pointSizeF() gleich
    -1, und jede Rechnung darauf ergibt eine unsichtbar kleine Schrift - genau
    das hat die Stundenzahlen im Kalender verschluckt. Deshalb zuerst
    pixelSize() abfragen und nur ersatzweise auf Punkt ausweichen.
    """
    font = QFont(base)
    font.setBold(bold)
    if base.pixelSize() > 0:
        font.setPixelSize(max(7, base.pixelSize() + delta))
    else:
        font.setPointSizeF(max(6.0, base.pointSizeF() + delta))
    return font



@dataclass
class MonthCell:
    """Kennzahlen eines Monats."""

    month: int
    hours: float = 0.0
    target: float = 0.0
    entries: int = 0
    booked_days: int = 0
    workdays: int = 0
    manual_hours: float = 0.0
    # Planungsmodus: offener Rest der Planung in diesem Monat, 0 = keine Planung.
    plan_hours: float = 0.0
    # Die Tickets mit den meisten Stunden im Monat (Nummer, Stunden, Eintrag),
    # fuellen die Kachel unten auf. Absteigend sortiert, hoechstens drei. Der
    # Eintrag dient dem Detail-Dialog beim Klick auf die Ticketnummer.
    top_tickets: list[tuple[str, float, WorklogEntry]] = field(default_factory=list)
    # Summen der Buchungsarten (Rufbereitschaft usw.) - nicht in ``hours``.
    booking: tuple[CategoryTotal, ...] = ()

    @property
    def ratio(self) -> float:
        """Anteil der gebuchten an den Sollstunden, hoechstens 1."""
        return min(1.0, self.hours / self.target) if self.target > 0 else 0.0

    @property
    def has_data(self) -> bool:
        """True, wenn fuer den Monat Buchungen vorliegen."""
        return self.entries > 0 or bool(self.booking)


@dataclass
class YearSummary:
    """Kennzahlen ueber das ganze Jahr."""

    actual: float    # Ist gesamt (Summe der gebuchten Stunden)
    target: float    # Soll gesamt (Arbeitstage x Stunden/Tag ueber alle Monate)
    forecast: float  # Hochrechnung: Ist der abgelaufenen + Soll der Restmonate


def plan_bar_fractions(hours: float, plan: float, target: float) -> tuple[float, float, float]:
    """Anteile des Monatsbalkens mit Planung: gebucht, geplant und die Lage der Soll-Marke.

    Die Schiene reicht bis zum groesseren von gebucht plus Plan und Soll.

    Returns:
        (Anteil gebucht, Anteil geplant, Lage der Soll-Marke), bezogen auf die volle Breite.
    """
    scale = max(hours + plan, target)
    if scale <= 0:
        return 0.0, 0.0, 0.0
    return hours / scale, plan / scale, target / scale


def paint_plan_bar(
    painter: QPainter, rect: QRectF, hours: float, plan: float, target: float, fill: QColor, p: Palette
) -> None:
    """Zeichnet den Monatsbalken mit dem Plan als zweitem Abschnitt hinter dem Gebuchten."""
    booked, planned, mark = plan_bar_fractions(hours, plan, target)
    radius = rect.height() / 2
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(p.border))
    painter.drawRoundedRect(rect, radius, radius)
    if booked > 0:
        painter.setBrush(fill)
        painter.drawRoundedRect(QRectF(rect.x(), rect.y(), rect.width() * booked, rect.height()), radius, radius)
    if planned > 0:
        tint = QColor(p.accent)
        tint.setAlpha(150)
        painter.setBrush(tint)
        start = rect.x() + rect.width() * booked
        painter.drawRoundedRect(QRectF(start, rect.y(), rect.width() * planned, rect.height()), radius, radius)
    if 0 < mark < 1:
        painter.setBrush(QColor(p.text_primary))
        x = rect.x() + rect.width() * mark
        painter.drawRect(QRectF(x - 1, rect.y() - 2, 2, rect.height() + 4))


def compute_year_summary(cells: list[MonthCell], elapsed_through_month: int) -> YearSummary:
    """Berechnet Ist, Soll und die Jahresend-Hochrechnung.

    Die Hochrechnung ist bewusst transparent und ohne Annahmen ueber den
    Verlauf: fuer die bereits abgelaufenen Monate (bis einschliesslich
    elapsed_through_month) zaehlt das tatsaechlich Gebuchte, fuer die noch
    offenen Monate das Soll - also "wenn der Rest des Jahres das Soll trifft".

    Args:
        cells:
            Die zwoelf Monatskacheln mit Ist- und Sollstunden.
        elapsed_through_month:
            Letzter als abgelaufen zaehlender Monat (1-12). 0 = ganzes Jahr
            liegt in der Zukunft (nur Soll), 12 = ganzes Jahr abgelaufen.

    Returns:
        Die Jahres-Kennzahlen.
    """
    actual = sum(cell.hours for cell in cells)
    target = sum(cell.target for cell in cells)
    forecast = sum(
        cell.hours if cell.month <= elapsed_through_month else cell.target for cell in cells
    )
    return YearSummary(actual=actual, target=target, forecast=forecast)


class YearView(QWidget):
    """Zwoelf Monatskacheln in drei Reihen."""

    month_selected = Signal(int)
    # Klick auf eine Top-Ticketnummer in einer Kachel - meldet den Eintrag.
    ticket_activated = Signal(object)

    COLUMNS = 4
    PADDING = 16
    GAP = 10

    def __init__(self, mode: Mode = Mode.DARK, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._mode = mode
        self._year = date.today().year
        self._cells: list[MonthCell] = [MonthCell(m) for m in range(1, 13)]
        self._summary = YearSummary(0.0, 0.0, 0.0)
        # Planungsmodus: offener Rest je Monat, leer = keine Planung.
        self._plan: dict[int, float] = {}
        # Trefferflaechen der Top-Ticketnummern (fuer Hover/Klick), neu je paintEvent.
        self._ticket_hits: list[tuple[QRectF, WorklogEntry]] = []
        self._hovered_ticket: WorklogEntry | None = None
        self.setMinimumHeight(400)
        self.setMouseTracking(True)

    # --- Inhalte --------------------------------------------------------

    def set_year(
        self,
        year: int,
        hours_by_month: dict[int, float],
        entries_by_month: dict[int, int],
        hours_per_day: float = 8.0,
        federal_state: str = "SN",
        booked_days_by_month: dict[int, int] | None = None,
        manual_by_month: dict[int, float] | None = None,
        top_tickets_by_month: dict[int, list[tuple[str, float, WorklogEntry]]] | None = None,
        booking_by_month: dict[int, tuple[CategoryTotal, ...]] | None = None,
    ) -> None:
        """Uebernimmt die Summen eines Jahres.

        ``hours_by_month`` und ``booked_days_by_month`` zaehlen nur normale
        Arbeit, die Buchungsarten kommen getrennt ueber ``booking_by_month``.
        """
        self._year = year
        holidays = HolidayService(federal_state)
        booked = booked_days_by_month or {}
        manual = manual_by_month or {}
        top_tickets = top_tickets_by_month or {}
        booking = booking_by_month or {}
        self._cells = []
        for month in range(1, 13):
            first = date(year, month, 1)
            last = date(year, month, _days_in_month(year, month))
            workdays = holidays.count_workdays(first, last)
            self._cells.append(
                MonthCell(
                    month=month,
                    hours=hours_by_month.get(month, 0.0),
                    target=workdays * hours_per_day,
                    entries=entries_by_month.get(month, 0),
                    booked_days=booked.get(month, 0),
                    workdays=workdays,
                    manual_hours=manual.get(month, 0.0),
                    top_tickets=top_tickets.get(month, []),
                    plan_hours=self._plan.get(month, 0.0),
                    booking=booking.get(month, ()),
                )
            )
        self._summary = compute_year_summary(self._cells, self._elapsed_month())
        self.update()

    def _elapsed_month(self) -> int:
        """Bis zu welchem Monat gilt das Jahr als abgelaufen (fuer die Prognose)."""
        today = date.today()
        if self._year < today.year:
            return 12
        if self._year > today.year:
            return 0
        return today.month

    def set_plan(self, plan_by_month: dict[int, float]) -> None:
        """Setzt den offenen Rest der Planung je Monat (leer = keine Planung)."""
        self._plan = {month: hours for month, hours in plan_by_month.items() if hours > 0}
        for cell in self._cells:
            cell.plan_hours = self._plan.get(cell.month, 0.0)
        self.update()

    @property
    def total_plan(self) -> float:
        """Offener Rest der Planung ueber das ganze Jahr."""
        return round(sum(self._plan.values()), 2)

    @property
    def booking_totals(self) -> list[CategoryTotal]:
        """Summen der Buchungsarten ueber das ganze Jahr."""
        return merge_totals(cell.booking for cell in self._cells)

    @property
    def total_booking_amount(self) -> float:
        """Betrag aller Buchungsarten ueber das Jahr."""
        return round(sum(total.amount for total in self.booking_totals), 2)

    @property
    def summary(self) -> YearSummary:
        """Die Jahres-Kennzahlen (Ist, Soll, Prognose)."""
        return self._summary

    def apply_mode(self, mode: Mode) -> None:
        """Uebernimmt ein anderes Erscheinungsbild."""
        self._mode = mode
        self.update()

    @property
    def cells(self) -> list[MonthCell]:
        """Die zwoelf Monatskacheln."""
        return self._cells

    @property
    def total_hours(self) -> float:
        """Summe ueber das ganze Jahr."""
        return sum(cell.hours for cell in self._cells)

    # --- Zeichnen -------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        p = palette_for(self._mode)
        painter.fillRect(self.rect(), QColor(p.bg_primary))

        # Trefferflaechen der Ticketnummern bei jedem Zeichnen neu aufbauen.
        self._ticket_hits = []

        # Kein Kopfstreifen mehr mit Ist/Soll/Prognose - dieselben Summen stehen
        # in der Summenleiste unten (Doppelung vermieden).
        for index, cell in enumerate(self._cells):
            self._paint_cell(painter, self._rect_for(index), cell)
        painter.end()

    def _rect_for(self, index: int) -> QRectF:
        """Platz einer Monatskachel."""
        rows = 12 // self.COLUMNS
        area = self.rect().adjusted(
            self.PADDING, self.PADDING, -self.PADDING, -self.PADDING
        )
        cell_w = (area.width() - self.GAP * (self.COLUMNS - 1)) / self.COLUMNS
        cell_h = (area.height() - self.GAP * (rows - 1)) / rows
        column, row = index % self.COLUMNS, index // self.COLUMNS
        return QRectF(
            area.x() + column * (cell_w + self.GAP),
            area.y() + row * (cell_h + self.GAP),
            cell_w,
            cell_h,
        )

    def _paint_cell(self, painter: QPainter, rect: QRectF, cell: MonthCell) -> None:
        """Zeichnet eine Monatskachel mit Balken."""
        p = palette_for(self._mode)
        today = date.today()
        current = self._year == today.year and cell.month == today.month

        painter.setBrush(QColor(p.bg_tertiary if cell.has_data else p.bg_secondary))
        painter.setPen(QColor(p.accent if current else p.border))
        painter.drawRoundedRect(rect, 10, 10)

        painter.setFont(scaled_font(self.font(), 0, bold=True))
        painter.setPen(QColor(p.text_primary if cell.has_data else p.text_tertiary))
        painter.drawText(
            rect.adjusted(14, 10, -14, 0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
            _MONTHS[cell.month - 1],
        )

        # Stundensumme
        hours_font = scaled_font(self.font(), 6, bold=True)
        hours_text = f"{cell.hours:.2f} h".replace(".", ",")
        painter.setFont(hours_font)
        painter.setPen(QColor(p.text_primary if cell.has_data else p.text_tertiary))
        painter.drawText(
            rect.adjusted(14, 32, -14, 0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop),
            hours_text,
        )
        if cell.plan_hours > 0:
            # Der Plan steht neben dem Gebuchten, kleiner und in der Akzentfarbe.
            plan_font = scaled_font(self.font(), 1, bold=True)
            plan_font.setItalic(True)
            offset = QFontMetricsF(hours_font).horizontalAdvance(hours_text) + 8
            painter.setFont(plan_font)
            painter.setPen(QColor(p.accent))
            hours_height = QFontMetricsF(hours_font).height()
            painter.drawText(
                QRectF(rect.x() + 14 + offset, rect.y() + 32, rect.width(), hours_height),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom),
                plan_text(cell.plan_hours),
            )

        # Kernwerte (Soll, gebuchte Tage, manueller Anteil) etwas groesser oben,
        # dann fuellen die Top-Tickets die restliche Kachelhoehe bis zum Balken -
        # so bleibt kein grosser Leerraum. Alles wird bei Bedarf am Balken gekappt.
        detail_font = scaled_font(self.font(), -1)
        line_height = QFontMetricsF(detail_font).height() + 5.0
        x_left = rect.x() + 14
        x_right = rect.right() - 14
        bar_top = rect.bottom() - 26.0
        y = rect.y() + 64.0

        painter.setFont(detail_font)
        core: list[tuple[str, QColor]] = [
            (f"von {cell.target:.0f} h Soll", QColor(p.text_tertiary)),
            (
                f"{cell.booked_days} / {cell.workdays} Tage",
                QColor(p.text_secondary if cell.has_data else p.text_tertiary),
            ),
        ]
        if cell.manual_hours > 0:
            core.append((f"davon manuell: {cell.manual_hours:.2f} h".replace(".", ","), QColor(p.orange)))
        for total in cell.booking:
            core.append((f"{total.category.label} {compact_hours(total.actual)}", category_qcolor(total.category)))
        for text, pen in core:
            if y + line_height > bar_top:
                break
            painter.setPen(pen)
            painter.drawText(
                QRectF(x_left, y, x_right - x_left, line_height),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                text,
            )
            y += line_height

        # Top-Tickets als Fueller (Ticket links, Stunden rechtsbuendig).
        if cell.top_tickets and y + line_height * 1.6 <= bar_top:
            y += 6.0
            painter.setFont(scaled_font(self.font(), -2, bold=True))
            painter.setPen(QColor(p.text_tertiary))
            painter.drawText(
                QRectF(x_left, y, x_right - x_left, line_height),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                "Top-Tickets",
            )
            y += line_height
            metrics = QFontMetricsF(detail_font)
            for ticket, hours, entry in cell.top_tickets:
                if y + line_height > bar_top:
                    break
                hours_text = _format_ticket_hours(hours)
                hours_width = metrics.horizontalAdvance(hours_text) + 6.0
                # Ticketnummer als Link: bei Hover unterstrichen und in Akzentfarbe.
                hovered = self._hovered_ticket is entry
                ticket_font = QFont(detail_font)
                ticket_font.setUnderline(hovered)
                painter.setFont(ticket_font)
                painter.setPen(QColor(p.accent if hovered else p.text_secondary))
                ticket_rect = QRectF(x_left, y, x_right - x_left - hours_width, line_height)
                painter.drawText(
                    ticket_rect,
                    int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                    ticket,
                )
                # Nur die Breite der tatsaechlichen Nummer als Trefferflaeche.
                hit_width = min(ticket_rect.width(), metrics.horizontalAdvance(ticket) + 4.0)
                self._ticket_hits.append((QRectF(x_left, y, hit_width, line_height), entry))
                painter.setFont(detail_font)
                painter.setPen(QColor(p.text_tertiary))
                painter.drawText(
                    QRectF(x_right - hours_width, y, hours_width, line_height),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    hours_text,
                )
                y += line_height

        # Auslastungsbalken am unteren Rand
        # Derselbe Balken wie in der Monatsansicht: Ueberstunden und Soll-Marke inklusive.
        bar_area = QRectF(rect.x() + 14, rect.bottom() - 20, rect.width() - 28, 6)
        reached = cell.target > 0 and cell.hours + 1e-6 >= cell.target
        fill = QColor(p.green if reached else p.orange)
        if cell.plan_hours > 0:
            paint_plan_bar(painter, bar_area, cell.hours, cell.plan_hours, cell.target, fill, p)
        else:
            paint_hours_bar(painter, bar_area, cell.hours, cell.target, fill, p)

    # --- Auswahl --------------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        # Klick auf eine Top-Ticketnummer oeffnet dieses Ticket (Link-Verhalten).
        entry = self._ticket_at(event.position().x(), event.position().y())
        if entry is not None:
            self.ticket_activated.emit(entry)
            return
        for index in range(12):
            if self._rect_for(index).contains(event.position()):
                self.month_selected.emit(index + 1)
                return

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        """Hebt eine ueberfahrene Top-Ticketnummer hervor (Hand-Cursor + Unterstrich)."""
        entry = self._ticket_at(event.position().x(), event.position().y())
        if entry is not self._hovered_ticket:
            self._hovered_ticket = entry
            self.setCursor(Qt.CursorShape.PointingHandCursor if entry is not None else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        """Verlaesst die Maus das Widget, verschwindet die Hervorhebung."""
        if self._hovered_ticket is not None:
            self._hovered_ticket = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self.update()
        super().leaveEvent(event)

    def _ticket_at(self, x: float, y: float) -> WorklogEntry | None:
        """Liefert den Eintrag, dessen Top-Ticketnummer unter dem Punkt liegt, sonst None."""
        point = QPointF(x, y)
        for rect, entry in self._ticket_hits:
            if rect.contains(point):
                return entry
        return None


def plan_text(hours: float) -> str:
    """Planangabe neben der Stundensumme einer Monatskachel, z.B. '+ 64,50 h'."""
    return f"+ {hours:.2f} h".replace(".", ",")


def _format_ticket_hours(hours: float) -> str:
    """Kompakte Stundenangabe fuer die Top-Tickets: '25 h', '4,5 h'."""
    text = f"{hours:.1f}".rstrip("0").rstrip(".")
    return f"{text.replace('.', ',')} h"


def _days_in_month(year: int, month: int) -> int:
    """Anzahl der Tage eines Monats."""
    import calendar

    return calendar.monthrange(year, month)[1]
