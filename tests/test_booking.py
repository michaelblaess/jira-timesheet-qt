"""Buchungsarten (Rufbereitschaft, Notfalleinsatz) in der Qt-Fassung.

Der Rechenkern ist mit der Textual-Fassung identisch, die Tests dazu ebenfalls.
Dazu kommen die Qt-Oberflaechen: Grid, Modelle, Kalender, Leiste, Jahr,
Dialoge und das Hauptfenster. "Heute" ist der 16.12.2026.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from jira_timesheet_qt.models.booking_category import (
    EMERGENCY_KEY,
    STANDBY_KEY,
    BookingCategory,
    JiraHours,
    default_categories,
    parse_categories,
    parse_ticket_categories,
)
from jira_timesheet_qt.models.export_column import CATEGORY_KEY, default_columns
from jira_timesheet_qt.models.settings import Settings
from jira_timesheet_qt.models.timesheet import Timesheet, TimesheetDay, WorklogEntry
from jira_timesheet_qt.services.booking import BookingResolver

RATE = 95.0
WORK_TICKET = "ABC-100"
STANDBY_TICKET = "ABC-200"
EMERGENCY_TICKET = "ABC-201"
HEUTE = date(2026, 12, 16)


def _entry(day: date, ticket: str, hours: float) -> WorklogEntry:
    return WorklogEntry(date=day, ticket=ticket, summary="", author="", budget="", hours=hours)


def _resolver() -> BookingResolver:
    return BookingResolver(
        default_categories(),
        {STANDBY_TICKET: STANDBY_KEY, EMERGENCY_TICKET: EMERGENCY_KEY},
    )


def _december() -> Timesheet:
    """100 h Arbeit an 20 Tagen plus vier Tage Rufbereitschaft zu je 2 h, Zuordnung eingetragen."""
    start = date(2026, 12, 1)
    days = [
        TimesheetDay(start + timedelta(days=i), [_entry(start + timedelta(days=i), WORK_TICKET, 5.0)])
        for i in range(20)
    ]
    standby_start = date(2026, 12, 27)
    days += [
        TimesheetDay(
            standby_start + timedelta(days=i), [_entry(standby_start + timedelta(days=i), STANDBY_TICKET, 2.0)]
        )
        for i in range(4)
    ]
    sheet = Timesheet(developer="", email="", date_from=start, date_to=date(2026, 12, 31), days=days)
    _resolver().assign(sheet.days)
    return sheet


class TestBookingCategory:
    def test_standby_rechnet_verfuegbarkeit_hoch(self) -> None:
        standby = BookingCategory(STANDBY_KEY, "Rufbereitschaft", 0.25, JiraHours.BILLABLE)
        assert standby.actual_hours(2.0) == 8.0
        assert standby.billable_hours(2.0) == 2.0
        assert standby.amount(2.0, RATE) == 190.0

    def test_notfall_mit_echter_zeit_verdoppelt_den_betrag(self) -> None:
        emergency = BookingCategory(EMERGENCY_KEY, "Notfalleinsatz", 2.0, JiraHours.ACTUAL)
        assert emergency.actual_hours(4.0) == 4.0
        assert emergency.billable_hours(4.0) == 8.0
        assert emergency.amount(4.0, RATE) == 760.0

    def test_notfall_mit_umgerechneter_zeit(self) -> None:
        emergency = BookingCategory(EMERGENCY_KEY, "Notfalleinsatz", 2.0, JiraHours.BILLABLE)
        assert emergency.actual_hours(8.0) == 4.0
        assert emergency.amount(8.0, RATE) == 760.0


class TestSplit:
    def test_hundert_stunden_plus_vier_tage_rufbereitschaft(self) -> None:
        """100 h Arbeit + 4 Tage Rufbereitschaft (je 2 h) = 108 h, 10.260 EUR."""
        start = date(2026, 12, 1)
        days = [
            TimesheetDay(start + timedelta(days=i), [_entry(start + timedelta(days=i), WORK_TICKET, 5.0)])
            for i in range(20)
        ]
        standby_start = date(2026, 12, 27)
        days += [
            TimesheetDay(
                standby_start + timedelta(days=i), [_entry(standby_start + timedelta(days=i), STANDBY_TICKET, 2.0)]
            )
            for i in range(4)
        ]

        split = _resolver().split(days, RATE)

        assert split.work_hours == 100.0
        assert split.work_amount == 9500.0
        assert len(split.totals) == 1
        standby = split.totals[0]
        assert standby.category.key == STANDBY_KEY
        assert standby.days == 4
        assert standby.booked == 8.0
        assert standby.actual == 32.0
        assert standby.billable == 8.0
        assert standby.amount == 760.0
        assert split.billable_hours == 108.0
        assert split.total_amount == 10260.0

    def test_notfall_wird_getrennt_ausgewiesen(self) -> None:
        day = date(2026, 12, 29)
        days = [TimesheetDay(day, [_entry(day, STANDBY_TICKET, 2.0), _entry(day, EMERGENCY_TICKET, 3.0)])]

        split = _resolver().split(days, RATE)

        assert split.work_hours == 0.0
        assert [t.category.key for t in split.totals] == [STANDBY_KEY, EMERGENCY_KEY]
        assert split.totals[1].amount == 570.0
        assert split.total_amount == 760.0

    def test_ticketschluessel_ist_case_insensitiv(self) -> None:
        entry = _entry(date(2026, 12, 28), STANDBY_TICKET.lower(), 2.0)
        category = _resolver().category_for(entry)
        assert category is not None
        assert category.key == STANDBY_KEY

    def test_zuordnung_auf_geloeschte_art_zaehlt_als_arbeit(self) -> None:
        resolver = BookingResolver(default_categories(), {STANDBY_TICKET: "gibtesnicht"})
        day = date(2026, 12, 28)
        split = resolver.split([TimesheetDay(day, [_entry(day, STANDBY_TICKET, 2.0)])], RATE)
        assert split.work_hours == 2.0
        assert split.totals == ()
        assert resolver.unknown_assignments() == {STANDBY_TICKET: "gibtesnicht"}


class TestParsing:
    def test_fehlender_eintrag_liefert_vorgaben(self) -> None:
        assert [c.key for c in parse_categories(None)] == [STANDBY_KEY, EMERGENCY_KEY]

    def test_leere_liste_bleibt_leer(self) -> None:
        assert parse_categories([]) == []

    @pytest.mark.parametrize("factor", [0, -1, "abc", None, True])
    def test_ungueltiger_faktor_wird_verworfen(self, factor: object) -> None:
        assert parse_categories([{"key": "x", "factor": factor}]) == []

    def test_faktor_mit_komma(self) -> None:
        assert parse_categories([{"key": "x", "factor": "0,5"}])[0].factor == 0.5

    def test_doppelter_schluessel_wird_verworfen(self) -> None:
        parsed = parse_categories([{"key": "x", "factor": 1}, {"key": "X", "factor": 2}])
        assert [c.factor for c in parsed] == [1.0]

    def test_ticket_zuordnung_wird_normalisiert(self) -> None:
        assert parse_ticket_categories({" abc-200 ": "Standby", "": "x", "ABC-1": ""}) == {"ABC-200": STANDBY_KEY}


class TestSettingsRoundtrip:
    def test_buchungsarten_ueberleben_speichern_und_laden(self) -> None:
        settings = Settings()
        settings.booking_categories = [
            BookingCategory(STANDBY_KEY, "Bereitschaft", 0.5, JiraHours.BILLABLE, "AA00FF"),
        ]
        settings.ticket_categories = {STANDBY_TICKET: STANDBY_KEY}
        settings.save()

        loaded = Settings.load()

        assert loaded.booking_categories == settings.booking_categories
        assert loaded.ticket_categories == {STANDBY_TICKET: STANDBY_KEY}


# --- Qt-Oberflaeche ------------------------------------------------------------


class _FesterTag(date):
    """date mit festem 'heute' (16.12.2026)."""

    @classmethod
    def today(cls) -> _FesterTag:
        return cls(HEUTE.year, HEUTE.month, HEUTE.day)


def _with_emergency() -> Timesheet:
    """Dezember plus 3 h Notfalleinsatz am letzten Bereitschaftstag."""
    sheet = _december()
    sheet.days[-1].entries.append(_entry(sheet.days[-1].date, EMERGENCY_TICKET, 3.0))
    _resolver().assign(sheet.days)
    return sheet


class TestGrid:
    def test_spalte_art_nur_mit_buchungsart(self) -> None:
        from jira_timesheet_qt.ui.grid_columns import build_columns

        assert CATEGORY_KEY not in [c.key for c in build_columns(default_columns())]
        assert CATEGORY_KEY in [c.key for c in build_columns(default_columns(), has_category=True)]

    def test_kennzeichen_und_spalte(self) -> None:
        from jira_timesheet_qt.ui.grid_columns import display_value

        entry = _december().days[-1].entries[0]
        categories = {c.key: c for c in default_categories()}
        assert display_value(entry, "description", 0.0, "", categories).startswith("Rufbereitschaft (25 %, 8,00h)")
        assert display_value(entry, CATEGORY_KEY, 0.0, "", categories) == "Rufbereitschaft"


class TestModelle:
    def test_flache_tabelle_tagessumme_nur_arbeit(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.ui.timesheet_model import TimesheetModel

        model = TimesheetModel()
        model.set_categories(default_categories())
        model.set_columns(default_columns(), "Vertrieb")
        sheet = _december()
        sheet.days[-1].entries.append(_entry(sheet.days[-1].date, WORK_TICKET, 1.0))
        _resolver().assign(sheet.days)
        model.set_timesheet(sheet)
        keys = model.column_keys()
        assert CATEGORY_KEY in keys
        last = model.rowCount() - 1
        standby_row = next(r for r in range(model.rowCount()) if model.entry_at(r).category == STANDBY_KEY)  # type: ignore[union-attr]
        day_col = keys.index("day_hours")
        # Am 30.12. stehen 2 h Bereitschaft und 1 h Arbeit - die Tagessumme ist 1 h.
        assert model.index(last, day_col).data(Qt.ItemDataRole.DisplayRole) == "1,00"
        color = model.index(standby_row, keys.index("ticket")).data(Qt.ItemDataRole.ForegroundRole)
        assert color is not None and color.name().upper() == "#2A9D8F"

    def test_reiner_bereitschaftstag_ohne_ampel(self, qapp: QApplication) -> None:
        from PySide6.QtGui import QColor

        from jira_timesheet_qt.ui.timesheet_model import TimesheetModel

        model = TimesheetModel()
        model.set_categories(default_categories())
        model.set_timesheet(_december())
        model.set_day_total_colors(QColor("#00ff00"), QColor("#ff0000"), 8.0)
        keys = model.column_keys()
        row = model.rowCount() - 1
        assert model.index(row, keys.index("day_hours")).data(Qt.ItemDataRole.ForegroundRole) is None

    def test_baum_gruppensumme_nur_arbeit(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.ui.timesheet_tree_model import TimesheetTreeModel

        model = TimesheetTreeModel()
        model.set_categories(default_categories())
        model.set_timesheet(_december())
        assert CATEGORY_KEY in model.column_keys()
        day_col = model.column_keys().index("day_hours")
        last_group = model.index(model.rowCount() - 1, day_col)
        assert last_group.data(Qt.ItemDataRole.DisplayRole) == "0,00"


class TestKalender:
    def test_bereitschaftstag_fehlt_nicht_und_zeigt_die_zeit(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.ui.calendar_view import CalendarView, DayState, booking_lines, day_state

        view = CalendarView()
        view.set_categories(default_categories())
        view.set_month(2026, 12, _december(), "SN", 8.0)
        cell = {c.day: c for c in view.cells}[date(2026, 12, 28)]
        assert cell.hours == 0.0
        assert day_state(cell, date(2027, 1, 5)) is DayState.BOOKED
        assert [text for text, _color, _italic in booking_lines(cell)] == ["Rufbereitschaft 8h"]

    def test_zusatzplanung_am_sonntag(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.ui.calendar_view import CalendarView, booking_lines

        view = CalendarView()
        view.set_month(2026, 12, None, "SN", 8.0)
        view.set_booking_forecast({date(2026, 12, 27): (default_categories()[0], 8.0)})
        cell = {c.day: c for c in view.cells}[date(2026, 12, 27)]
        assert [(text, italic) for text, _color, italic in booking_lines(cell)] == [("Plan Rufbereitschaft 8h", True)]


class TestLeiste:
    def test_liste_rechnet_ueber_alle_toepfe(self) -> None:
        """Mit Notfalleinsatz, sonst kann die Pruefung die alte Rechnung nicht von der neuen trennen."""
        from jira_timesheet_qt.i18n import format_eur
        from jira_timesheet_qt.ui.summary_bar import build_summary_segments

        settings = Settings()
        settings.hourly_rate = RATE
        segments = {s.label: s.value for s in build_summary_segments(_with_emergency(), settings, 21)}
        assert segments["Ist"] == "100,00 h"
        assert segments["Netto"] == format_eur(10830.0)
        assert "32h (8h)" in segments["Rufbereitschaft"]
        assert format_eur(570.0) in segments["Notfalleinsatz"]

    def test_jahr_rechnet_den_topf_ein(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.i18n import format_eur
        from jira_timesheet_qt.ui.summary_bar import SummaryBar

        totals = _resolver().split_entries(_december().days[-1].entries, RATE).totals
        bar = SummaryBar()
        bar.show_year(100.0, 1700.0, 1700.0, hourly_rate=RATE, vat_rate=19.0, booking=totals)
        texts = [label.text() for label in bar.findChildren(type(bar._label("", "")))]
        assert format_eur(100 * RATE + 190.0) in texts


class TestJahr:
    def test_kachel_und_jahressummen(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.ui.year_view import YearView

        booking = (
            _resolver()
            .split_entries(
                [_entry(date(2026, 12, 27) + timedelta(days=i), STANDBY_TICKET, 2.0) for i in range(4)], RATE
            )
            .totals
        )
        view = YearView()
        view.set_year(2026, {12: 100.0}, {12: 20}, booking_by_month={12: booking})
        assert view.total_hours == 100.0
        assert view.cells[11].booking == booking
        assert view.total_booking_amount == 760.0


class TestDialoge:
    def test_manuelle_zeit_mit_art(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.ui.manual_entry_dialog import ManualEntryDialog

        dialog = ManualEntryDialog(customers=["Vertrieb"], default_customer="Vertrieb", categories=default_categories())
        dialog.summary.setText("Rufbereitschaft Feiertage")
        dialog.hours.setText("2")
        dialog.category.setCurrentIndex(dialog.category.findData(STANDBY_KEY))
        entry = dialog._build_entry()
        assert entry is not None and entry.category == STANDBY_KEY

    def test_geloeschte_art_bleibt_beim_bearbeiten(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.services.manual_entry_service import ManualEntry
        from jira_timesheet_qt.ui.manual_entry_dialog import ManualEntryDialog

        alt = ManualEntry(entry_date=HEUTE, summary="x", hours=1.0, category="gibtesnicht")
        dialog = ManualEntryDialog(customers=[], default_customer="", entry=alt, categories=default_categories())
        entry = dialog._build_entry()
        assert entry is not None and entry.category == "gibtesnicht"

    def test_forecast_mit_zusatzplanung(self, qapp: QApplication) -> None:
        from PySide6.QtCore import QDate

        from jira_timesheet_qt.ui.forecast_dialog import ForecastDialog

        dialog = ForecastDialog(start=HEUTE, end=date(2026, 12, 23), hours_per_day=8.0, categories=default_categories())
        assert dialog.booking is not None and dialog.booking_start is not None and dialog.booking_end is not None
        dialog.booking.setCurrentIndex(dialog.booking.findData(STANDBY_KEY))
        dialog.booking_start.setDate(QDate(2026, 12, 27))
        dialog.booking_end.setDate(QDate(2026, 12, 30))
        plan, message = dialog.build_plan()
        assert message == ""
        assert plan is not None and plan.booking is not None
        assert (plan.booking.category, plan.booking.start, plan.booking.end) == (
            STANDBY_KEY,
            date(2026, 12, 27),
            date(2026, 12, 30),
        )

    def test_einstellungen_neue_art_und_zuordnung(self, qapp: QApplication) -> None:
        from jira_timesheet_qt.ui.settings_dialog import SettingsDialog

        settings = Settings()
        settings.ticket_categories = {STANDBY_TICKET: STANDBY_KEY}
        dialog = SettingsDialog(settings)
        try:
            assert dialog._booking_fields[0].tickets.text() == STANDBY_TICKET
            dialog._booking_fields[0].factor.setValue(50.0)
            dialog._booking_fields[1].name.setText("")  # Notfall entfernen
            dialog._add_category_block(None, [])
            neu = dialog._booking_fields[-1]
            neu.name.setText("Wochenenddienst")
            neu.factor.setValue(150.0)
            neu.tickets.setText("abc-300")
            result = dialog.result_settings()
        finally:
            dialog.close()
        assert [(c.key, c.factor) for c in result.booking_categories] == [
            (STANDBY_KEY, 0.5),
            ("wochenenddienst", 1.5),
        ]
        assert result.ticket_categories == {STANDBY_TICKET: STANDBY_KEY, "ABC-300": "wochenenddienst"}


class TestDatenbank:
    def test_art_ueberlebt_speichern_und_laden(self, tmp_path: Path) -> None:
        from jira_timesheet_qt.services.manual_entry_service import ManualEntry, ManualEntryService

        with ManualEntryService(db_path=tmp_path / "manual.db") as service:
            entry_id = service.add(ManualEntry(entry_date=HEUTE, summary="x", hours=2.0, category=STANDBY_KEY))
            loaded = service.get(entry_id)
        assert loaded is not None and loaded.category == STANDBY_KEY


class TestExport:
    def test_markdown_spalte_art_nur_mit_buchungsart(self) -> None:
        from jira_timesheet_qt.services.markdown_exporter import MarkdownExporter

        labels = {c.key: c.label for c in default_categories()}
        mit = MarkdownExporter(category_labels=labels).render(_december())
        start = date(2026, 12, 1)
        ohne = MarkdownExporter(category_labels=labels).render(
            Timesheet("", "", start, date(2026, 12, 31), [TimesheetDay(start, [_entry(start, WORK_TICKET, 8.0)])])
        )
        assert "| Art |" in next(line for line in mit.splitlines() if line.startswith("| KW"))
        assert "| Art |" not in next(line for line in ohne.splitlines() if line.startswith("| KW"))


@pytest.fixture
def fenster(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> object:
    """Hauptfenster im Dezember 2026 mit zugeordneter Rufbereitschaft, Stundensatz 95 EUR."""
    from jira_timesheet_qt.ui import main_window as main_window_module
    from jira_timesheet_qt.ui.main_window import MainWindow
    from jira_timesheet_qt.ui.theme import Mode

    monkeypatch.setattr(main_window_module, "date", _FesterTag)
    settings = Settings()
    settings.hourly_rate = RATE
    settings.ticket_categories = {STANDBY_TICKET: STANDBY_KEY}
    win = MainWindow(settings, Mode.DARK)
    win._year, win._month = 2026, 12
    sheet = _december()
    for day in sheet.days:
        for entry in day.entries:
            entry.category = ""  # das Fenster muss selbst zuordnen
    sheet.days = [d for d in sheet.days if d.date <= date(2026, 12, 27)]
    win.set_timesheet(sheet)
    return win


class TestHauptfenster:
    def test_zuordnung_beim_laden(self, fenster: object) -> None:
        from jira_timesheet_qt.ui.main_window import MainWindow

        assert isinstance(fenster, MainWindow)
        assert fenster._real_ts is not None
        assert fenster._real_ts.days[-1].entries[0].category == STANDBY_KEY
        assert CATEGORY_KEY in fenster._model.column_keys()

    def test_zusatzplanung_in_kalender_und_betrag(self, fenster: object) -> None:
        from jira_timesheet_qt.services.forecast import BookingPlan, ForecastPlan
        from jira_timesheet_qt.ui.main_window import MainWindow

        assert isinstance(fenster, MainWindow)
        fenster.set_forecast_plan(
            ForecastPlan(
                HEUTE,
                HEUTE,
                0.25,
                booking=BookingPlan(STANDBY_KEY, date(2026, 12, 27), date(2026, 12, 30), 8.0),
            )
        )
        cells = {c.day: c for c in fenster._calendar.cells}
        assert cells[date(2026, 12, 27)].booking_plan is not None
        # Der 27. ist schon gebucht (8 h verfuegbar), drei Tage bleiben offen: 3 x 8 h x 25 % x 95.
        assert fenster._booking_rest_amount(date(2026, 12, 1), date(2026, 12, 31)) == 570.0

    def test_geaenderte_zuordnung_wirkt_sofort(self, fenster: object) -> None:
        from jira_timesheet_qt.ui.main_window import MainWindow

        assert isinstance(fenster, MainWindow)
        fenster._settings.ticket_categories = {}
        fenster._apply_booking_categories()
        assert fenster._real_ts is not None
        assert fenster._real_ts.days[-1].entries[0].category == ""
        assert CATEGORY_KEY not in fenster._model.column_keys()

    def test_einstellungsdialog_loest_die_neuzuordnung_aus(
        self, fenster: object, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Der echte Weg: Dialog bestaetigt, Zuordnung entfernt - die Ansicht zieht nach."""
        from PySide6.QtWidgets import QDialog

        from jira_timesheet_qt.ui import main_window as main_window_module
        from jira_timesheet_qt.ui.main_window import MainWindow

        assert isinstance(fenster, MainWindow)
        neu = Settings.load()
        neu.hourly_rate = RATE
        neu.ticket_categories = {}

        class _Dialog:
            DialogCode = QDialog.DialogCode

            def __init__(self, *_args: object) -> None:
                pass

            def exec(self) -> int:
                return int(QDialog.DialogCode.Accepted)

            def result_settings(self) -> Settings:
                return neu

        monkeypatch.setattr(main_window_module, "SettingsDialog", _Dialog)
        fenster.open_settings()
        assert fenster._real_ts is not None
        assert fenster._real_ts.days[-1].entries[0].category == ""
