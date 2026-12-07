"""Planungsmodus (Forecast): Rechenkern, Dialog, Ansichten und Hauptfenster.

"Heute" ist in allen Tests der 07.12.2026 - fest verdrahtet, damit kein Test am
echten Datum haengt. In der TUI ist genau daran ein Test auf dem CI-Runner
gescheitert (Testdatum = echtes Datum, verzoegerter Sprung auf "heute").
"""

from __future__ import annotations

from datetime import date

import pytest
from PySide6.QtCore import QDate, QSortFilterProxyModel, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from jira_timesheet_qt.models.export_column import default_columns
from jira_timesheet_qt.models.settings import Settings
from jira_timesheet_qt.models.timesheet import Timesheet, TimesheetDay, WorklogEntry
from jira_timesheet_qt.services.forecast import ForecastPlan, build_forecast
from jira_timesheet_qt.services.holiday_service import HolidayService
from jira_timesheet_qt.ui import main_window as main_window_module
from jira_timesheet_qt.ui.calendar_view import FORECAST_ARROW, CalendarView, tooltip_html
from jira_timesheet_qt.ui.forecast_dialog import ForecastDialog
from jira_timesheet_qt.ui.grid_columns import PLAN_LABEL, build_columns
from jira_timesheet_qt.ui.main_window import MainWindow
from jira_timesheet_qt.ui.summary_bar import forecast_segments
from jira_timesheet_qt.ui.theme import Mode
from jira_timesheet_qt.ui.timesheet_model import ENTRY_ROLE, TimesheetModel
from jira_timesheet_qt.ui.timesheet_tree_model import TimesheetTreeModel
from jira_timesheet_qt.ui.year_view import YearView, plan_bar_fractions

HEUTE = date(2026, 12, 7)
_KEYS = [c.key for c in build_columns(default_columns())]
_DESC = _KEYS.index("description")
_HOURS = _KEYS.index("hours")
_DAY = _KEYS.index("day_hours")
_DATE = _KEYS.index("date")


class _FesterTag(date):
    """date mit festem 'heute'."""

    @classmethod
    def today(cls) -> _FesterTag:
        return cls(HEUTE.year, HEUTE.month, HEUTE.day)


def _plan() -> ForecastPlan:
    """Michaels Dezember: 07. bis 16.12., 8 h, am letzten Tag 9,25 h."""
    return ForecastPlan(start=HEUTE, end=date(2026, 12, 16), hours_per_day=8.0, last_day_hours=9.25)


def _forecast() -> dict[date, float]:
    return build_forecast(_plan(), HolidayService("SN").is_workday, HEUTE)


def _dezember() -> Timesheet:
    """Ein Eintrag am 07.12. mit 0,75 h - der Rest des Monats ist offen."""
    eintrag = WorklogEntry(date=HEUTE, ticket="PROJ-1", summary="Termin", author="x", budget="", hours=0.75)
    return Timesheet(
        developer="x",
        email="",
        date_from=date(2026, 12, 1),
        date_to=date(2026, 12, 31),
        days=[TimesheetDay(date=HEUTE, entries=[eintrag])],
    )


class TestRechenkern:
    def test_wochenende_faellt_heraus_und_letzter_tag_weicht_ab(self) -> None:
        forecast = _forecast()
        assert len(forecast) == 8
        assert date(2026, 12, 12) not in forecast  # Samstag
        assert forecast[date(2026, 12, 16)] == 9.25

    def test_vergangene_tage_ohne_plan(self) -> None:
        plan = ForecastPlan(start=date(2026, 12, 1), end=date(2026, 12, 8), hours_per_day=8.0)
        assert min(build_forecast(plan, HolidayService("SN").is_workday, HEUTE)) == HEUTE


class TestDialog:
    def test_gueltige_eingabe(self, qapp: QApplication) -> None:
        dialog = ForecastDialog(start=HEUTE, end=date(2026, 12, 16), hours_per_day=8.0)
        dialog.last_day.setText("9,25")
        plan, message = dialog.build_plan()
        assert message == ""
        assert plan == _plan()

    def test_ende_vor_start(self, qapp: QApplication) -> None:
        dialog = ForecastDialog(start=HEUTE, end=HEUTE, hours_per_day=8.0)
        dialog.end.setDate(QDate(2026, 12, 1))
        plan, message = dialog.build_plan()
        assert plan is None
        assert "Ende" in message

    @pytest.mark.parametrize("text", ["", "abc", "0", "30"])
    def test_ungueltige_stunden(self, qapp: QApplication, text: str) -> None:
        dialog = ForecastDialog(start=HEUTE, end=HEUTE, hours_per_day=8.0)
        dialog.hours.setText(text)
        assert dialog.build_plan()[0] is None

    def test_datum_im_feld_letzter_tag_wird_abgelehnt(self, qapp: QApplication) -> None:
        dialog = ForecastDialog(start=HEUTE, end=HEUTE, hours_per_day=8.0)
        dialog.last_day.setText("16.12.2026")
        plan, message = dialog.build_plan()
        assert plan is None
        assert "letzten Tag" in message

    def test_fehler_steht_im_dialog(self, qapp: QApplication) -> None:
        dialog = ForecastDialog(start=HEUTE, end=HEUTE, hours_per_day=8.0)
        dialog.hours.setText("")
        dialog._on_show()
        assert dialog.result_plan() is None
        assert not dialog.error.isHidden()


class TestMonat:
    def _kalender(self) -> CalendarView:
        view = CalendarView(Mode.DARK)
        view.set_month(2026, 12, _dezember(), "SN", 8.0)
        view.set_forecast(_forecast())
        return view

    def test_tagesplan_in_der_kachel(self, qapp: QApplication) -> None:
        cells = {c.day: c for c in self._kalender().cells}
        # Heute zeigt den vollen Tagesplan, nicht den Rest - Michaels Einwand aus der TUI.
        assert cells[HEUTE].plan == 8.0
        assert cells[HEUTE].plan_rest == 7.25
        assert cells[date(2026, 12, 12)].plan == 0.0
        assert "Plan 8,00 h" in tooltip_html(cells[HEUTE], 8.0)

    def test_woche_zaehlt_nur_den_offenen_rest(self, qapp: QApplication) -> None:
        view = self._kalender()
        rests = view.week_plan_rests()
        kws = [kw for kw, _ in view.week_summaries()]
        assert rests[kws.index(50)] == 39.25  # 7,25 + 4 x 8
        assert rests[kws.index(51)] == 25.25  # 8 + 8 + 9,25

    def test_planung_bleibt_beim_neuaufbau_des_monats(self, qapp: QApplication) -> None:
        view = self._kalender()
        view.set_month(2026, 12, _dezember(), "SN", 8.0)
        assert {c.day: c for c in view.cells}[HEUTE].plan == 8.0

    def test_ohne_planung_kein_plan(self, qapp: QApplication) -> None:
        view = self._kalender()
        view.set_forecast({})
        assert all(c.plan == 0.0 for c in view.cells)


class TestJahr:
    def test_plan_in_der_kachel_und_ueber_set_year_hinweg(self, qapp: QApplication) -> None:
        view = YearView(Mode.DARK)
        view.set_year(2026, {12: 35.5}, {12: 10})
        view.set_plan({12: 64.5, 11: 0.0})
        assert view.cells[11].plan_hours == 64.5
        assert view.total_plan == 64.5
        view.set_year(2026, {12: 36.0}, {12: 11})
        assert view.cells[11].plan_hours == 64.5

    def test_balkenanteile(self) -> None:
        booked, planned, mark = plan_bar_fractions(35.5, 64.5, 176.0)
        assert booked == pytest.approx(35.5 / 176.0)
        assert planned == pytest.approx(64.5 / 176.0)
        assert mark == 1.0
        # Ueber dem Soll reicht die Schiene bis gebucht plus Plan.
        assert plan_bar_fractions(100.0, 100.0, 160.0)[2] == pytest.approx(0.8)


class TestSummenleiste:
    def test_stunden_und_betrag(self) -> None:
        segments = forecast_segments(65.25, 95.0)
        assert [s.label for s in segments] == ["Forecast", "Forecast netto"]
        assert segments[0].value == "65,25 h"
        assert "6.198,75" in segments[1].value

    def test_kompakt_fuer_das_jahr(self) -> None:
        segments = forecast_segments(1900.75, 95.0, compact=True)
        assert len(segments) == 1
        assert segments[0].value.startswith("1.900,75 h / ")

    def test_ohne_stundensatz_nur_stunden(self) -> None:
        assert len(forecast_segments(10.0, 0.0)) == 1


class TestListen:
    def test_flache_tabelle_planzeilen_ohne_eintrag(self, qapp: QApplication) -> None:
        model = TimesheetModel()
        model.set_timesheet(_dezember())
        model.set_forecast(_forecast())
        assert model.rowCount() == 1 + 8
        assert model.entry_at(1) is None
        assert model.plan_day_at(1) == HEUTE
        assert model.day_at(1) == HEUTE
        assert model.index(1, _DESC).data() == PLAN_LABEL
        assert model.index(1, _HOURS).data() == "8,00"
        # Tagessumme der Planzeile: gebucht plus Rest = Tagesplan.
        assert model.index(1, _DAY).data() == f"{FORECAST_ARROW}8,00"
        assert model.index(1, _DESC).data(ENTRY_ROLE) is None
        assert not model.flags(model.index(1, _HOURS)) & Qt.ItemFlag.ItemIsEditable

    def test_flache_tabelle_planung_ausserhalb_des_zeitraums_bleibt_draussen(self, qapp: QApplication) -> None:
        model = TimesheetModel()
        model.set_timesheet(_dezember())
        model.set_forecast({date(2027, 1, 4): 8.0})
        assert model.rowCount() == 1

    def test_suche_blendet_planzeilen_aus(self, qapp: QApplication) -> None:
        model = TimesheetModel()
        model.set_timesheet(_dezember())
        model.set_forecast(_forecast())
        proxy = QSortFilterProxyModel()
        proxy.setSourceModel(model)
        proxy.setFilterKeyColumn(-1)
        proxy.setFilterFixedString("PROJ")
        assert proxy.rowCount() == 1

    def test_sortierung_nach_datum_mischt_planzeilen_ein(self, qapp: QApplication) -> None:
        model = TimesheetModel()
        model.set_timesheet(_dezember())
        model.set_forecast(_forecast())
        proxy = QSortFilterProxyModel()
        proxy.setSourceModel(model)
        proxy.setSortRole(Qt.ItemDataRole.UserRole + 1)
        proxy.sort(_DATE, Qt.SortOrder.DescendingOrder)
        assert proxy.index(0, _DATE).data() == "16.12.2026"

    def test_baum_planzeile_unter_buchung_und_eigene_gruppe(self, qapp: QApplication) -> None:
        model = TimesheetTreeModel()
        model.set_day_total_colors(QColor("green"), QColor("red"), 8.0)
        model.set_timesheet(_dezember())
        model.set_forecast(_forecast())
        assert model.rowCount() == 8
        heute = model.index(0, 0)
        assert model.rowCount(heute) == 2
        plan = model.index(1, _DESC, heute)
        assert plan.data() == PLAN_LABEL
        assert model.entry_at_index(plan) is None
        assert model.day_at_index(plan) == HEUTE
        assert model.index(1, _DAY, heute).data() == f"{FORECAST_ARROW}8,00"
        # 08.12. ohne Buchung: Gruppe mit nur der Planzeile, ohne "0 Eintraege" und 0,00.
        morgen = model.index(1, 0)
        assert model.rowCount(morgen) == 1
        assert model.index(1, _DATE).data() == "08.12.2026"
        assert model.index(1, _DESC).data() == ""
        assert model.index(1, _DAY).data() == ""
        assert model.index(1, _DAY).data(Qt.ItemDataRole.ForegroundRole) is None
        assert model.index(0, _DESC, morgen).data() == PLAN_LABEL

    def test_mehr_gebucht_als_geplant(self, qapp: QApplication) -> None:
        """Tagessumme der Planzeile ist gebucht plus Rest - nie kleiner als das Gebuchte."""
        flach = TimesheetModel()
        flach.set_timesheet(_dezember())
        flach.set_forecast({HEUTE: 0.5})
        assert flach.index(1, _HOURS).data() == "0,50"
        assert flach.index(1, _DAY).data() == f"{FORECAST_ARROW}0,75"
        baum = TimesheetTreeModel()
        baum.set_timesheet(_dezember())
        baum.set_forecast({HEUTE: 0.5})
        assert baum.index(1, _DAY, baum.index(0, 0)).data() == f"{FORECAST_ARROW}0,75"

    def test_baum_ohne_planung_wie_bisher(self, qapp: QApplication) -> None:
        model = TimesheetTreeModel()
        model.set_timesheet(_dezember())
        model.set_forecast({})
        assert model.rowCount() == 1
        assert model.rowCount(model.index(0, 0)) == 1


@pytest.fixture
def fenster(qapp: QApplication, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    """Hauptfenster im Dezember 2026, heute = 07.12., Stundensatz 95 EUR."""
    monkeypatch.setattr(main_window_module, "date", _FesterTag)
    settings = Settings()
    settings.hourly_rate = 95.0
    win = MainWindow(settings, Mode.DARK)
    win._year, win._month = 2026, 12
    win.set_timesheet(_dezember())
    return win


class TestHauptfenster:
    def test_planung_erreicht_alle_ansichten(self, fenster: MainWindow) -> None:
        fenster.set_forecast_plan(_plan())
        assert fenster._commands.get("view.forecast").action.isChecked()
        assert {c.day: c for c in fenster._calendar.cells}[HEUTE].plan == 8.0
        assert fenster._model.rowCount() == 9
        assert fenster._year_view.cells[11].plan_hours == 64.5
        assert fenster._rest_between(date(2026, 12, 1), date(2026, 12, 31)) == 64.5

    def test_umschalter_entfernt_und_merkt_sich_die_planung(self, fenster: MainWindow) -> None:
        fenster.set_forecast_plan(_plan())
        fenster.toggle_forecast()
        assert fenster._forecast_plan is None
        assert fenster._forecast_last == _plan()
        assert not fenster._commands.get("view.forecast").action.isChecked()
        assert fenster._model.rowCount() == 1
        assert fenster._year_view.total_plan == 0.0

    def test_kein_arbeitstag_laesst_den_modus_aus(self, fenster: MainWindow) -> None:
        samstag = date(2026, 12, 12)
        fenster.set_forecast_plan(ForecastPlan(start=samstag, end=samstag, hours_per_day=8.0))
        assert fenster._forecast_plan is None
        assert fenster._forecast_last is not None

    def test_dialog_vorgaben_heute_bis_monatsende(self, fenster: MainWindow) -> None:
        vorgaben = fenster._forecast_defaults()
        assert vorgaben["start"] == HEUTE
        assert vorgaben["end"] == date(2026, 12, 31)
        assert vorgaben["hours_per_day"] == fenster._settings.hours_per_day

    def test_summenleiste_der_liste_nennt_den_forecast(self, fenster: MainWindow) -> None:
        fenster.set_forecast_plan(_plan())
        fenster._go_to_view(0)
        texte = [label.text() for label in fenster._summary.findChildren(type(fenster._summary._label("", "")))]
        assert "Forecast" in texte
        assert "65,25 h / 6.198,75 €" in texte
