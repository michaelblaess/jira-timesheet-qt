"""Dialog des Planungsmodus: Zeitraum und Stunden je Tag fuer den Forecast.

Entspricht dem Forecast-Dialog der TUI. Der Dialog liefert nur einen
ForecastPlan zurueck - gerechnet und angezeigt wird im Hauptfenster, gespeichert
wird nichts.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from jira_timesheet_qt.models.booking_category import BookingCategory
from jira_timesheet_qt.services.forecast import BookingPlan, ForecastPlan
from jira_timesheet_qt.services.hours_parser import parse_hours

FIELD_WIDTH = 240


def _to_date(value: QDate) -> date:
    """Wandelt ein QDate in ein date."""
    return date(value.year(), value.month(), value.day())


def _format_hours(hours: float) -> str:
    """Stunden als Dezimalzahl mit Komma, ohne ueberfluessige Nullen."""
    return f"{hours:g}".replace(".", ",")


class ForecastDialog(QDialog):
    """Fragt Start, Ende und Stunden je Tag fuer den Planungsmodus ab."""

    def __init__(
        self,
        *,
        start: date,
        end: date,
        hours_per_day: float,
        last_day_hours: float | None = None,
        categories: list[BookingCategory] | None = None,
        booking: BookingPlan | None = None,
        availability_per_day: float = 8.0,
        parent: QWidget | None = None,
    ) -> None:
        """Baut den Dialog mit Vorgabewerten auf.

        Args:
            start: Vorgabe für den ersten geplanten Tag.
            end: Vorgabe für den letzten geplanten Tag.
            hours_per_day: Vorgabe für die Stunden je Arbeitstag.
            last_day_hours: Vorgabe für den letzten Tag, None = leer.
            categories: Buchungsarten für die Zusatzplanung, leer = kein Feld dafür.
            booking: Vorgabe der Zusatzplanung, None = keine.
            availability_per_day: Tatsächliche Zeit je Tag der Zusatzplanung.
            parent: Elternfenster.
        """
        super().__init__(parent)
        self._result: ForecastPlan | None = None
        self.setWindowTitle("Forecast planen")
        self.setMinimumWidth(480)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QWidget()
        form = QFormLayout(body)
        form.setContentsMargins(24, 22, 24, 12)
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)

        self.start = self._date_edit(start)
        form.addRow(self._label("Start"), self.start)
        self.end = self._date_edit(end)
        form.addRow(self._label("Ende"), self.end)

        self.hours = QLineEdit(_format_hours(hours_per_day))
        self.hours.setFixedWidth(FIELD_WIDTH)
        self.hours.setPlaceholderText("z.B. 8 oder 7,5")
        form.addRow(self._label("Stunden je Tag"), self.hours)

        self.last_day = QLineEdit(_format_hours(last_day_hours) if last_day_hours is not None else "")
        self.last_day.setFixedWidth(FIELD_WIDTH)
        self.last_day.setPlaceholderText("leer = wie alle anderen Tage")
        form.addRow(self._label("Stunden letzter Tag"), self.last_day)

        self._categories = list(categories or [])
        self._availability = availability_per_day
        self.booking: QComboBox | None = None
        self.booking_start: QDateEdit | None = None
        self.booking_end: QDateEdit | None = None
        if self._categories:
            self._add_booking_rows(form, booking, start, end)

        hint = QLabel("Wochenenden und Feiertage zählen nicht. Gespeichert wird nichts.")
        hint.setObjectName("SettingsHint")
        hint.setWordWrap(True)
        form.addRow("", hint)

        self.error = QLabel("")
        self.error.setObjectName("ForecastError")
        self.error.setWordWrap(True)
        self.error.setVisible(False)
        form.addRow("", self.error)

        outer.addWidget(body)
        outer.addWidget(self._buttons())

    # --- Ergebnis -------------------------------------------------------

    def result_plan(self) -> ForecastPlan | None:
        """Liefert die Planung (nur nach erfolgreichem Bestätigen)."""
        return self._result

    def build_plan(self) -> tuple[ForecastPlan | None, str]:
        """Baut die Planung aus den Feldern.

        Bewusst ohne UI-Rückmeldung, damit die Prüfung ohne Dialog testbar ist.

        Returns:
            Die Planung und eine leere Meldung, oder None und der Grund.
        """
        start = _to_date(self.start.date())
        end = _to_date(self.end.date())
        if end < start:
            return None, "Das Ende liegt vor dem Start."
        hours = parse_hours(self.hours.text())
        if hours is None or hours > 24:
            return None, "Bitte die Stunden je Tag angeben, z.B. 8 oder 7,5."
        last_text = self.last_day.text().strip()
        last_day_hours: float | None = None
        if last_text:
            last_day_hours = parse_hours(last_text)
            if last_day_hours is None or last_day_hours > 24:
                return None, "Bitte für den letzten Tag Stunden angeben, z.B. 4, oder das Feld leer lassen."
        booking, message = self._build_booking()
        if message:
            return None, message
        plan = ForecastPlan(start=start, end=end, hours_per_day=hours, last_day_hours=last_day_hours, booking=booking)
        return plan, ""

    def _add_booking_rows(self, form: QFormLayout, booking: BookingPlan | None, start: date, end: date) -> None:
        """Zusatzplanung einer Buchungsart (Rufbereitschaft usw.), auch über freie Tage."""
        self.booking = QComboBox()
        self.booking.setFixedWidth(FIELD_WIDTH)
        self.booking.addItem("Keine Buchungsart", "")
        for category in self._categories:
            self.booking.addItem(category.label, category.key)
        if booking is not None:
            index = self.booking.findData(booking.category)
            if index >= 0:
                self.booking.setCurrentIndex(index)
        form.addRow(self._label("Zusätzlich"), self.booking)
        self.booking_start = self._date_edit(booking.start if booking is not None else start)
        form.addRow(self._label("Von (Buchungsart)"), self.booking_start)
        self.booking_end = self._date_edit(booking.end if booking is not None else end)
        form.addRow(self._label("Bis (Buchungsart)"), self.booking_end)
        note = QLabel(
            "Die Buchungsart wird an jedem Kalendertag geplant, auch am Wochenende und an "
            f"Feiertagen, mit {_format_hours(self._availability)} h tatsächlicher Zeit je Tag."
        )
        note.setObjectName("SettingsHint")
        note.setWordWrap(True)
        form.addRow("", note)

    def _build_booking(self) -> tuple[BookingPlan | None, str]:
        """Liest die Zusatzplanung: Plan oder None, dazu eine Fehlermeldung oder leer."""
        if self.booking is None or self.booking_start is None or self.booking_end is None:
            return None, ""
        key = self.booking.currentData()
        if not isinstance(key, str) or not key:
            return None, ""
        start = _to_date(self.booking_start.date())
        end = _to_date(self.booking_end.date())
        if end < start:
            return None, "Bei der Buchungsart liegt das Ende vor dem Start."
        return BookingPlan(key, start, end, self._availability), ""

    def _on_show(self) -> None:
        """Prüft die Eingaben und schließt den Dialog bei Erfolg."""
        plan, message = self.build_plan()
        if plan is None:
            self.error.setText(message)
            self.error.setVisible(True)
            return
        self._result = plan
        self.accept()

    # --- Bausteine ------------------------------------------------------

    @staticmethod
    def _date_edit(value: date) -> QDateEdit:
        edit = QDateEdit()
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("dd.MM.yyyy")
        edit.setDate(QDate(value.year, value.month, value.day))
        edit.setFixedWidth(FIELD_WIDTH)
        return edit

    @staticmethod
    def _label(text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("SettingsLabel")
        label.setMinimumWidth(140)
        return label

    def _buttons(self) -> QWidget:
        row = QWidget()
        row.setObjectName("DialogButtons")
        layout = QHBoxLayout(row)
        layout.setContentsMargins(24, 14, 24, 16)
        layout.setSpacing(10)
        layout.addStretch(1)

        show = QPushButton("Anzeigen")
        show.setProperty("variant", "primary")
        show.setDefault(True)
        show.clicked.connect(self._on_show)
        layout.addWidget(show)

        cancel = QPushButton("Abbrechen")
        cancel.clicked.connect(self.reject)
        layout.addWidget(cancel)
        return row
