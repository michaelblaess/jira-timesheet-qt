"""Hauptfenster: verdrahtet Menue, Toolbar, Reiter, Ansichten und Summenleiste.

Aufbau nahe an der TUI: eine Reiterleiste (Liste/Kalender/Jahr) ueber einem
QStackedWidget, Monatsnavigation und Suche in der Toolbar, darunter die
Ansicht in voller Breite, unten die Summenleiste. Die Details eines Eintrags
kommen als modaler Dialog (Doppelklick/Toolbar/Kontextmenue), nicht als fester
Bereich.
"""

from __future__ import annotations

import calendar
import contextlib
import webbrowser
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Any

import qtawesome as qta
from PySide6.QtCore import (
    QEasingCurve,
    QEvent,
    QModelIndex,
    QObject,
    QPoint,
    QSettings,
    QSize,
    QSortFilterProxyModel,
    Qt,
    QThread,
    QTimer,
    QUrl,
    QVariantAnimation,
    Signal,
)
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QDesktopServices,
    QIcon,
    QKeyEvent,
    QKeySequence,
    QShortcut,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFrame,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTabBar,
    QTableView,
    QToolBar,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from jira_timesheet_qt import __app_name__, __version__
from jira_timesheet_qt.i18n import format_number, t
from jira_timesheet_qt.models.booking_category import BookingCategory
from jira_timesheet_qt.models.settings import ACCESS_FIELDS, Settings, normalize_color
from jira_timesheet_qt.models.timesheet import Timesheet, WorklogEntry
from jira_timesheet_qt.services.anonymizer import (
    FAKE_HOST,
    anonymize_board,
    anonymize_flow,
    anonymize_performance,
    anonymize_timesheet,
    log_censor_map,
)
from jira_timesheet_qt.services.booking import BookingResolver, CategoryTotal, group_by_day, summarize
from jira_timesheet_qt.services.forecast import (
    ForecastPlan,
    build_booking_forecast,
    build_forecast,
    open_rest,
    rest_in_month,
)
from jira_timesheet_qt.services.holiday_service import HolidayService
from jira_timesheet_qt.services.manual_entry_service import ManualEntryService
from jira_timesheet_qt.services.new_tickets import WINDOWS
from jira_timesheet_qt.services.performance import PERIODS, PerformanceReport
from jira_timesheet_qt.services.team import TeamMember, add_person, from_storage, to_storage
from jira_timesheet_qt.services.ticket_board import AccountIdError, Board, Group, Marker, Role, check_account_id
from jira_timesheet_qt.services.ticket_board import Ticket as BoardTicket
from jira_timesheet_qt.services.ticket_flow import EDGE_KINDS, FLOW_PERIODS, FlowLoad
from jira_timesheet_qt.services.ticket_preview import IssuePreviewCache, TicketPreviewData, german_datetime
from jira_timesheet_qt.ui.about_dialog import AboutDialog
from jira_timesheet_qt.ui.arrow_cursor import use_arrow_cursor
from jira_timesheet_qt.ui.avatar_worker import AvatarWorker
from jira_timesheet_qt.ui.busy_indicator import BusyIndicator
from jira_timesheet_qt.ui.calendar_view import CalendarView, DayCell
from jira_timesheet_qt.ui.cell_delegate import CellDelegate
from jira_timesheet_qt.ui.detail_dialog import TicketDetailDialog
from jira_timesheet_qt.ui.export_service import ExportService
from jira_timesheet_qt.ui.forecast_dialog import ForecastDialog
from jira_timesheet_qt.ui.hero_background import HeroBackground
from jira_timesheet_qt.ui.icons import app_icon, load_icon
from jira_timesheet_qt.ui.jira_worker import TicketPreviewWorker, WorklogWorker
from jira_timesheet_qt.ui.log_dock import Level, LogDock
from jira_timesheet_qt.ui.manual_entry_dialog import ManualEntryDialog
from jira_timesheet_qt.ui.menu import Command, CommandRegistry, MenuBuilder, MenuDefinition, missing_commands
from jira_timesheet_qt.ui.new_tickets_view import NewTicketsView
from jira_timesheet_qt.ui.new_tickets_worker import NewTicketsWorker
from jira_timesheet_qt.ui.performance_view import PerformanceView
from jira_timesheet_qt.ui.performance_worker import PerformanceWorker
from jira_timesheet_qt.ui.settings_dialog import SettingsDialog
from jira_timesheet_qt.ui.summary_bar import SummaryBar, SummarySegment, booking_segments, forecast_segments
from jira_timesheet_qt.ui.theme import (
    SCALES,
    Mode,
    apply_color_scheme_settings,
    effects_of,
    palette_for,
    set_accent,
    set_color_scheme,
    set_effects,
    set_scale,
)
from jira_timesheet_qt.ui.ticket_board_view import TicketBoardView
from jira_timesheet_qt.ui.ticket_board_worker import (
    MODE_ASSIGNED,
    MODE_RELEVANT,
    MODE_TEAM,
    TicketBoardWorker,
    TicketStatsWorker,
    config_from,
)
from jira_timesheet_qt.ui.ticket_flow_view import GUEST, TicketFlowView
from jira_timesheet_qt.ui.ticket_flow_worker import TicketFlowWorker
from jira_timesheet_qt.ui.ticket_preview import TicketPreview
from jira_timesheet_qt.ui.timesheet_model import ENTRY_ROLE, SORT_ROLE, TimesheetModel
from jira_timesheet_qt.ui.timesheet_tree_model import TimesheetTreeModel
from jira_timesheet_qt.ui.toast import Toast
from jira_timesheet_qt.ui.year_view import YearView

# Dauer der Fahrt, mit der die Vorschau herein- und hinausgleitet.
PREVIEW_SLIDE_MS = 200
# So breit bleibt die Liste mindestens neben der Vorschau. Braucht eine Seite
# mehr (Teamflow: Stern plus Seitenleiste), gilt ihre eigene Mindestbreite.
PREVIEW_LIST_MIN = 480

_VIEWS = (
    "Stundenzettel",
    "Monat",
    "Jahr",
    "Meine Tickets",
    "Meine Aktivitäten",
    "Mein Team",
    "Neue Tickets",
    "Performance-Booster",
    "Teamflow",
)

# Welche Stapelseite welche Ticket-Ansicht ist. Aus _VIEWS abgeleitet,
# damit eine neue Ansicht die Zuordnung nicht stillschweigend verschiebt.
_BOARD_MODES: dict[int, str] = {
    _VIEWS.index("Meine Tickets"): MODE_ASSIGNED,
    _VIEWS.index("Meine Aktivitäten"): MODE_RELEVANT,
    _VIEWS.index("Mein Team"): MODE_TEAM,
}

# Stapelseite der Jahresansicht. Aus _VIEWS abgeleitet wie _BOARD_MODES,
# damit eine neue Ansicht die Nummer nicht stillschweigend verschiebt.
_YEAR_VIEW: int = _VIEWS.index("Jahr")

# Stapelseite des Performance-Boosters, ebenso abgeleitet.
_PERF_VIEW: int = _VIEWS.index("Performance-Booster")
# Stapelseite der neuen Tickets, ebenso abgeleitet.
_NEW_VIEW: int = _VIEWS.index("Neue Tickets")
# Stapelseite des Teamflows, ebenso abgeleitet.
_FLOW_VIEW: int = _VIEWS.index("Teamflow")
# Stapelseite der Monatsansicht - stand bis 09/2026 als feste 1 im Code.
_MONTH_VIEW: int = _VIEWS.index("Monat")

# Abruf-Kanaele mit je eigenem Zaehler. Monat und Jahr laufen gleichzeitig,
# seit F5 den Stundenzettel immer mitzieht - ein gemeinsamer Zaehler wuerde
# das zuerst gestartete Ergebnis verwerfen. Die Ticket-Ansichten fuehren
# ihre eigenen Zaehler in _board_generation.
_CHANNEL_MONTH = "month"
_CHANNEL_YEAR = "year"

# Farbe des Pile-of-Shame-Werts in der Statusleiste (Hex ohne #).
_SHAME_COLOR = "C0392B"

_MONTHS = (
    "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
)


def _month_name(month: int) -> str:
    """Deutscher Monatsname zu einer Monatszahl von 1 bis 12."""
    return _MONTHS[month - 1] if 1 <= month <= len(_MONTHS) else ""


def _top_tickets(entries: list[WorklogEntry], limit: int = 3) -> list[tuple[str, float, WorklogEntry]]:
    """Tickets mit den meisten Stunden, absteigend - je (Nummer, Stunden, Eintrag).

    Der Eintrag ist der erste Worklog dieses Tickets und dient dem Detail-Dialog
    (die Ticket-Kopfdaten - Beschreibung, Status, Typ - sind fuer alle Worklogs
    desselben Tickets gleich).
    """
    hours: dict[str, float] = {}
    first: dict[str, WorklogEntry] = {}
    for entry in entries:
        if entry.ticket:
            hours[entry.ticket] = hours.get(entry.ticket, 0.0) + entry.hours
            first.setdefault(entry.ticket, entry)
    ranked = sorted(hours.items(), key=lambda item: item[1], reverse=True)[:limit]
    return [(ticket, total, first[ticket]) for ticket, total in ranked]


# Zustand der Statuszeile -> Ebene im Meldungsfenster.
_LEVELS = {"error": Level.ERROR, "busy": Level.INFO, "": Level.SUCCESS}


class MainWindow(QMainWindow):
    """Fensterrahmen der Anwendung."""

    # Meldet den Wunsch nach einem anderen Erscheinungsbild ("dark"/"light").
    theme_changed = Signal(str)

    def __init__(self, settings: Settings, mode: Mode) -> None:
        super().__init__()
        self._settings = settings
        self._mode = mode
        self._worker: WorklogWorker | None = None
        # Laufende Nummer je Abruf. Ein QThread laesst sich nicht abbrechen -
        # ein ueberholter Faden laeuft also zu Ende, sein Ergebnis wird aber
        # anhand dieser Nummer verworfen.
        self._load_generation = 0
        # Eigener Zaehler fuer die Jahresansicht. Monat und Jahr teilten sich
        # bis zum 04.09.2026 einen: laufen beide zugleich - seit F5 den
        # Stundenzettel immer mitzieht, ist das der Normalfall -, entwertete
        # der spaeter gestartete das Ergebnis des frueheren.
        self._year_generation = 0
        # Laeuft gerade ein Monatsabruf? Der Leerzustand muss das wissen: seit
        # dem Autostart steht die Karte schon da, waehrend die Daten noch
        # unterwegs sind - "Keine Eintraege in diesem Zeitraum" waere dann eine
        # Aussage ueber einen Stand, den noch niemand kennt.
        self._loading_month = False
        # Alle noch laufenden Faeden, auch die ueberholten. Beim Schliessen muss
        # auf jeden davon gewartet werden, sonst zerstoert Qt einen laufenden
        # Faden mitsamt dem Fenster.
        self._running_workers: list[QThread] = []
        # Je Ticket-Ansicht eine eigene Abruf-Nummer: beide laden
        # unabhaengig voneinander, ein Ergebnis darf das andere nicht
        # entwerten.
        self._board_generation: dict[str, int] = {MODE_ASSIGNED: 0, MODE_RELEVANT: 0, MODE_TEAM: 0}
        # Beim ersten Wechsel in einen Ticket-Reiter wird automatisch
        # geladen - wie in der Jahresansicht. Danach nur noch auf Zuruf
        # ueber die Werkzeugleiste.
        self._board_loaded: dict[str, bool] = {MODE_ASSIGNED: False, MODE_RELEVANT: False, MODE_TEAM: False}
        # Die echten Ergebnisse. Die Ansicht zeigt im Screenshot-Modus
        # eine Dummy-Kopie - die Rohdaten bleiben hier, damit sich der
        # Modus verlustfrei zurueckschalten laesst.
        self._real_boards: dict[str, Board | None] = {
            MODE_ASSIGNED: None,
            MODE_RELEVANT: None,
            MODE_TEAM: None,
        }
        # Person, die ueber einen Link in "Mein Team" steht, ohne auf der
        # Merkliste zu sein. Lebt nur bis zum Programmende.
        self._team_guest: TeamMember | None = None
        # Performance-Booster: eigener Abrufzaehler, eigenes Geladen-Flag und
        # der echte Bericht - die Ansicht zeigt im Screenshot-Modus eine Kopie.
        self._perf_generation = 0
        self._perf_loaded = False
        self._real_perf: PerformanceReport | None = None
        # Ticketfluss: eigener Zaehler, Geladen-Flag, echter Abruf wie beim
        # Booster. Dazu der Gast, der per Klick in die Mitte kam, und die
        # eigenen Kennungen - sie stehen erst nach dem ersten eigenen Abruf fest.
        self._flow_generation = 0
        self._flow_loaded = False
        self._real_flow: FlowLoad | None = None
        self._flow_guest: TeamMember | None = None
        self._own_ids: tuple[str, ...] = ()
        # Neue Tickets: ebenso eigener Zaehler und eigenes Geladen-Flag.
        self._new_generation = 0
        self._new_loaded = False
        # Angezeigter Stundenzettel (bei aktiver Anonymisierung die Dummy-Kopie).
        self._timesheet: Timesheet | None = None
        # Echte Rohdaten - bleiben erhalten, damit die Anonymisierung reversibel
        # ist. Monat und (separat geladenes) Jahr getrennt gehalten.
        self._real_ts: Timesheet | None = None
        self._year_ts: Timesheet | None = None
        # Planungsmodus: aktive Planung (None = aus) und die zuletzt benutzte,
        # damit der Dialog nach dem Ausschalten mit denselben Werten aufgeht.
        # Gespeichert wird nichts - die Planung lebt nur in dieser Sitzung.
        self._forecast_plan: ForecastPlan | None = None
        self._forecast_last: ForecastPlan | None = None
        self._forecast: dict[date, float] = {}
        # Screenshot-Modus: ersetzt Tickets, Texte, Autoren und Zugangsdaten in
        # allen Ansichten durch Dummy-Werte. Echte Daten bleiben im Cache.
        self._anonymize = False
        # Zuletzt in der Liste gewaehlter Eintrag - fuer den Details-Befehl aus
        # Toolbar/Menue (Doppelklick und Kontextmenue bringen ihren mit).
        self._current_entry: WorklogEntry | None = None
        # Ticket-Vorschau: eigener Zaehler, damit ein ueberholter Abruf nicht in
        # der Vorschau landet, wenn inzwischen eine andere Zeile gewaehlt ist.
        self._preview_generation = 0
        # Entprellt die Auswahl - wer mit den Pfeiltasten durch die Liste
        # laeuft, soll nicht jede Zeile einzeln abrufen.
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(250)
        self._preview_timer.timeout.connect(self._update_preview)
        self._qsettings = QSettings("michaelblaess", "jira-timesheet-qt")

        # Nur der reine Name: QApplication traegt den Anzeigenamen selbst bei,
        # sonst steht er doppelt in der Titelleiste.
        self.setWindowTitle(f"{__app_name__} {__version__}")
        self.resize(1280, 780)
        self.setMinimumSize(940, 560)

        today = date.today()
        self._year = today.year
        self._month = today.month
        # Summen je Monat, gefuellt sobald ein Monat geladen wurde.
        self._year_hours: dict[int, float] = {}
        self._year_entries: dict[int, int] = {}
        # Gebuchte Tage und manueller Anteil je Monat (fuer die Jahreskacheln).
        self._year_booked: dict[int, int] = {}
        self._year_manual: dict[int, float] = {}
        # Top-Tickets je Monat (Nummer, Stunden, Eintrag) - fuellen die Jahreskacheln.
        self._year_top: dict[int, list[tuple[str, float, WorklogEntry]]] = {}
        # Summen der Buchungsarten je Monat (Rufbereitschaft usw.), getrennt von der Arbeit.
        self._year_booking: dict[int, tuple[CategoryTotal, ...]] = {}
        # Fuer welches Jahr die Jahresansicht zuletzt vollstaendig geladen wurde.
        self._year_loaded_for: int | None = None
        # True, waehrend Spaltenbreiten programmatisch gesetzt werden - verhindert,
        # dass die eigene sectionResized-Reaktion sie faelschlich als Nutzerbreite
        # speichert.
        self._adjusting_columns = False

        self._model = TimesheetModel(self)
        self._proxy = QSortFilterProxyModel(self)
        self._proxy.setSourceModel(self._model)
        self._proxy.setSortRole(SORT_ROLE)
        self._proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._proxy.setFilterKeyColumn(-1)

        # Nach Tag gruppierte Ansicht (umschaltbar). Rekursives Filtern haelt
        # eine Gruppe, sobald ein Eintrag den Suchbegriff enthaelt.
        self._tree_model = TimesheetTreeModel(self)
        self._tree_proxy = QSortFilterProxyModel(self)
        self._tree_proxy.setSourceModel(self._tree_model)
        self._tree_proxy.setSortRole(SORT_ROLE)
        self._tree_proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._tree_proxy.setFilterKeyColumn(-1)
        self._tree_proxy.setRecursiveFilteringEnabled(True)
        self._grouped = bool(self._qsettings.value("grouped", False, type=bool))
        # Gemerkter Auf-/Zuklapp-Zustand der gruppierten Ansicht - ueberlebt
        # Monatswechsel und das Speichern der Einstellungen (Modell-Reset).
        self._groups_collapsed = bool(self._qsettings.value("groups_collapsed", False, type=bool))

        # Inline-Aenderungen an manuellen Eintraegen persistieren.
        self._model.manual_edited.connect(self._persist_inline_edit)
        self._tree_model.manual_edited.connect(self._persist_inline_edit)

        # Spalten-Konfiguration aus den Einstellungen in die Modelle uebernehmen,
        # BEVOR die Ansichten gebaut werden - sonst zeigt der erste Aufbau die
        # Standard-Spalten statt der konfigurierten.
        self._model.set_columns(self._settings.export_columns, self._settings.default_customer)
        self._tree_model.set_columns(self._settings.export_columns, self._settings.default_customer)

        # Einfaerbung manueller Eintraege und die Soll-Ist-Ampel der Tagessummen
        # aus den Einstellungen uebernehmen.
        self._apply_manual_color()
        self._apply_day_total_colors()

        self._build_ui()
        use_arrow_cursor(self)
        # Erneut, jetzt existiert die Summenleiste - damit auch ihr Ist-Wert die
        # Soll-Ist-Ampel bekommt (der Aufruf vor dem Bau konnte sie nicht setzen).
        self._apply_day_total_colors()
        self._install_shortcuts()
        self._restore_geometry()
        self._update_period_labels()
        # Zuletzt, und nach restoreState: ein hide() vor dem ersten Anzeigen
        # des Fensters haelt nicht, sobald danach noch etwas ins Fenster
        # geschrieben wird - der Bildlauf hebt das Verstecken wieder auf.
        self._log.setVisible(self._settings.log_visible)

        # Fehlt der Zugang, aber eine Sicherung hat ihn: nach dem Anzeigen des
        # Fensters ANBIETEN (nicht still heilen) - deferred, damit der modale
        # Dialog erst nach dem ersten Zeichnen kommt.
        QTimer.singleShot(0, self._maybe_offer_restore)
        # Fuer den Blick am Morgen: auf Wunsch gleich die neuen Tickets zeigen.
        # Deferred wie oben, damit der Wechsel erst nach dem ersten Zeichnen laedt.
        if self._settings.start_with_new_tickets:
            QTimer.singleShot(0, lambda: self._go_to_view(_NEW_VIEW))

    # --- Aufbau ---------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget()
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Ansichtswahl als Reiter (wie in der TUI) statt Seitenleiste.
        self._tabs = QTabBar()
        self._tabs.setObjectName("ViewTabs")
        self._tabs.setExpanding(False)
        self._tabs.setDrawBase(False)
        self._tabs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        for name in _VIEWS:
            self._tabs.addTab(name)
        self._tabs.currentChanged.connect(self._on_view_changed)
        outer.addWidget(self._tabs)

        self._list_stack = QStackedWidget()
        self._list_stack.addWidget(self._build_empty_state())
        self._list_stack.addWidget(self._build_table())
        self._list_stack.addWidget(self._build_tree())

        self._calendar = CalendarView(self._mode)
        self._calendar.day_selected.connect(self._on_day_selected)
        self._calendar.day_activated.connect(self._on_day_activated)
        # Klick auf eine Ticketnummer in der Kachel oeffnet genau diesen Eintrag.
        self._calendar.ticket_activated.connect(self._show_detail)

        self._year_view = YearView(self._mode)
        self._year_view.month_selected.connect(self._on_month_selected)
        # Klick auf eine Top-Ticketnummer in einer Jahreskachel oeffnet den Eintrag.
        self._year_view.ticket_activated.connect(self._show_detail)

        self._assigned_board = TicketBoardView(
            "Meine Tickets", with_charts=True, mode=self._mode
        )
        self._assigned_board.detail_requested.connect(self._show_detail)
        self._assigned_board.report_requested.connect(self.open_ticket_report)
        self._relevant_board = TicketBoardView("Meine Aktivitäten", with_assignees=True)
        self._relevant_board.detail_requested.connect(self._show_detail)
        self._relevant_board.report_requested.connect(self.open_ticket_report)
        # Ohne Auswertung: "Mein Team" bleibt die Ticketliste. Kennzahlen je
        # Person stehen im eigenen Reiter Performance-Booster.
        self._team_board = TicketBoardView("Mein Team", with_members=True)
        self._team_board.detail_requested.connect(self._show_detail)
        self._team_board.report_requested.connect(self.open_ticket_report)
        self._team_board.member_changed.connect(self._on_member_changed)
        self._team_board.guest_add_requested.connect(self._add_guest_to_roster)
        for board_view in (self._assigned_board, self._relevant_board, self._team_board):
            board_view.person_requested.connect(self.show_person_tickets)
            board_view.team_add_requested.connect(self.add_person_to_team)
            board_view.ticket_selected.connect(
                lambda _ticket, view=board_view: self._on_board_ticket_selected(view)
            )
        self._performance = PerformanceView(self._mode)
        stored_period = str(self._qsettings.value("performance/period", "") or "")
        if stored_period in PERIODS:
            self._performance.set_period(stored_period)
        self._performance.member_changed.connect(lambda _name: self._load_performance())
        self._performance.period_changed.connect(self._on_perf_period_changed)
        self._performance.ticket_selected.connect(lambda _key: self._on_perf_ticket_selected())
        self._performance.hint_ticket_clicked.connect(self._on_perf_hint_ticket)
        self._ticket_flow = TicketFlowView(self._mode)
        stored_flow_period = str(self._qsettings.value("ticket_flow/period", "") or "")
        if stored_flow_period in FLOW_PERIODS:
            self._ticket_flow.set_period(stored_flow_period)
        stored_kinds = str(self._qsettings.value("ticket_flow/kinds", "") or "")
        if stored_kinds:
            self._ticket_flow.set_kinds(tuple(k for k in stored_kinds.split(",") if k in EDGE_KINDS))
        self._ticket_flow.member_changed.connect(lambda _name: self._load_ticket_flow())
        self._ticket_flow.period_changed.connect(self._on_flow_period_changed)
        self._ticket_flow.kinds_changed.connect(
            lambda: self._qsettings.setValue("ticket_flow/kinds", ",".join(self._ticket_flow.current_kinds()))
        )
        self._ticket_flow.avatars_needed.connect(self._load_avatars)
        self._ticket_flow.ticket_selected.connect(lambda _key: self._on_flow_ticket_selected())
        self._ticket_flow.report_requested.connect(self.open_ticket_report)
        self._ticket_flow.person_requested.connect(self.show_person_tickets)
        self._ticket_flow.team_add_requested.connect(self.add_person_to_team)
        self._ticket_flow.person_clicked.connect(self._on_flow_person_clicked)
        self._ticket_flow.ticket_activated.connect(self._open_flow_ticket)
        self._new_tickets = NewTicketsView()
        stored_window = str(self._qsettings.value("new_tickets/window", "") or "")
        if stored_window in WINDOWS:
            self._new_tickets.set_window(stored_window)
        self._new_tickets.window_changed.connect(lambda kind: self._qsettings.setValue("new_tickets/window", kind))
        self._new_tickets.count_changed.connect(self._on_new_count)
        self._new_tickets.detail_requested.connect(self._show_detail)
        self._new_tickets.report_requested.connect(self.open_ticket_report)
        self._new_tickets.ticket_selected.connect(lambda _key: self._on_new_ticket_selected())
        self._new_tickets.person_requested.connect(self.show_person_tickets)
        self._new_tickets.team_add_requested.connect(self.add_person_to_team)
        self._apply_board_settings()

        # Stundenzettel links, Ticket-Vorschau rechts. Die Vorschau steht nur,
        # wenn sie in den Einstellungen eingeschaltet ist.
        self._preview = TicketPreview(self._mode)
        self._preview.refresh_requested.connect(lambda: self._update_preview(force=True))
        self._preview.person_requested.connect(self.show_person_tickets)
        self._preview.close_requested.connect(self._close_preview)
        # Die Vorschau gleitet beim ersten gewaehlten Ticket herein, in der
        # zuletzt gezogenen Breite. 0 = noch nie gezogen, dann zwei Fuenftel.
        self._preview_min_width = self._preview.minimumWidth()
        stored_width = self._qsettings.value("preview/width", 0, type=int)
        self._preview_width = stored_width if isinstance(stored_width, int) else 0
        self._preview_anim: QVariantAnimation | None = None
        # Der Trenner, in den die Vorschau nach der Fahrt zurueckkehrt.
        self._preview_anim_host: QSplitter | None = None
        self._preview_anim_show = False
        self._preview_anim_ms = PREVIEW_SLIDE_MS
        self._width_hosts: set[int] = set()
        self._list_splitter = QSplitter(Qt.Orientation.Horizontal)
        self._list_splitter.setObjectName("PreviewSplitter")
        self._list_splitter.setChildrenCollapsible(False)
        self._list_splitter.addWidget(self._list_stack)
        self._list_splitter.addWidget(self._preview)
        self._list_splitter.setStretchFactor(0, 3)
        self._list_splitter.setStretchFactor(1, 2)
        self._watch_preview_width(self._list_splitter)

        self._stack = QStackedWidget()
        self._stack.addWidget(self._list_splitter)
        self._stack.addWidget(self._calendar)
        self._stack.addWidget(self._year_view)
        self._stack.addWidget(self._assigned_board)
        self._stack.addWidget(self._relevant_board)
        self._stack.addWidget(self._team_board)
        self._stack.addWidget(self._new_tickets)
        self._stack.addWidget(self._performance)
        self._stack.addWidget(self._ticket_flow)
        outer.addWidget(self._stack, 1)
        # Eine Vorschau fuer alle Listen: sie zieht mit der sichtbaren Seite um.
        # Am Stapel statt am Reiter, weil manche Wege die Seite direkt setzen.
        self._stack.currentChanged.connect(self._on_page_changed)
        self._list_stack.currentChanged.connect(self._sync_preview_visibility)
        self._apply_preview_setting()

        self._summary = SummaryBar(self._mode)

        self.setCentralWidget(central)

        # Echte QStatusBar mit Panels: links die ansichtsabhaengige Summenleiste
        # (Fortschritt + Kennzahlen) ueber die volle Breite, rechts als dauerhaftes
        # Panel der Eintrags-/Stunden-Zaehler, ganz rechts der Groessengriff.
        self._status = QLabel("Bereit")
        self._status.setObjectName("StatusBar")
        self._status.setContentsMargins(12, 5, 12, 5)
        # Deutlich sichtbares Kennzeichen des Screenshot-Modus - nur eingeblendet,
        # solange anonymisiert wird.
        self._anon_badge = QLabel(t("subtitle.anonymized"))
        self._anon_badge.setObjectName("AnonBadge")
        self._anon_badge.setContentsMargins(10, 3, 10, 3)
        self._anon_badge.setVisible(False)
        # Unbestimmter Fortschrittsbalken: ein Abruf kann je nach Leitung
        # und Ticketzahl eine Minute dauern, und eine leere Maske ohne jedes
        # Lebenszeichen sieht aus wie ein Absturz. Bereich 0..0 heisst "laeuft,
        # Dauer unbekannt" - eine Prozentzahl waere hier erfunden. Die
        # Darstellung waehlt der Anwender unter Darstellung.
        self._busy = BusyIndicator(self._mode, self._settings.busy_indicator)
        self._busy.setVisible(False)

        status_bar = QStatusBar()
        status_bar.setSizeGripEnabled(True)
        status_bar.addWidget(self._summary, 1)
        status_bar.addPermanentWidget(self._anon_badge)
        status_bar.addPermanentWidget(self._busy)
        status_bar.addPermanentWidget(self._status)
        self.setStatusBar(status_bar)

        # Schwebende Kurzmeldung (Toast) ueber den Ansichten, unten rechts.
        self._toast = Toast(central)

        self._log = LogDock(self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self._log)
        self._log.resize(self._log.width(), 180)
        self._log.write("Bereit")

        self._install_menu()

    # --- Datengetriebenes Menue -----------------------------------------

    def _install_menu(self) -> None:
        """Baut die Menueleiste aus der JSON-Definition (datengetrieben).

        Struktur kommt aus resources/menu.json, Verhalten aus der Registry -
        verbunden nur ueber die Command-ID. Dieselbe Definition koennte ueber
        die 'toolbar'-Surface auch eine QToolBar erzeugen (siehe MenuBuilder).
        """
        from importlib import resources

        self._commands = CommandRegistry()
        self._register_commands(self._commands)

        raw = (resources.files("jira_timesheet_qt") / "resources" / "menu.json").read_text(
            encoding="utf-8"
        )
        definition = MenuDefinition.model_validate_json(raw)

        missing = missing_commands(definition, self._commands.ids())
        if missing:
            self._log.write(f"Menue verweist auf unbekannte Commands: {sorted(missing)}", Level.ERROR)

        builder = MenuBuilder(self._commands, owner=self, tr=t, icon_loader=self._menu_icon)
        self.setMenuBar(builder.build_menubar(definition.menubar, self))

        # Dieselbe Definition, zweite Oberflaeche: die 'toolbar'-Surface.
        toolbar = builder.build_toolbar(definition.menubar, self)
        toolbar.setObjectName("MainToolBar")  # fuer saveState/restoreState
        toolbar.setMovable(False)
        self._build_toolbar_extras(toolbar)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)

        self._menu_definition = definition
        self._toolbar = toolbar

        # Erklaerender Tooltip fuer den Screenshot-Modus (Menue und Toolbar teilen
        # sich die eine QAction, der Builder setzt selbst keinen Tooltip).
        anon_action = self._commands.get("view.anonymize").action
        if anon_action is not None:
            anon_action.setToolTip(t("tooltip.anonymize"))

    def _build_toolbar_extras(self, toolbar: QToolBar) -> None:
        """Ergaenzt die Toolbar um Monatsnavigation (mittig) und Suche (rechts).

        Zwei dehnbare Zwischenraeume schieben die Monatsnavigation in die Mitte,
        das Suchfeld sitzt danach am rechten Rand.
        """
        toolbar.addWidget(self._stretch())

        self._prev_button = self._nav_button("chevron-left", "Vorheriger Monat", lambda: self._shift_month(-1))
        toolbar.addWidget(self._prev_button)

        self._month_label = QLabel("Kein Zeitraum")
        self._month_label.setObjectName("ToolbarMonth")
        self._month_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._month_label.setMinimumWidth(150)
        toolbar.addWidget(self._month_label)

        self._next_button = self._nav_button("chevron-right", "Nächster Monat", lambda: self._shift_month(1))
        toolbar.addWidget(self._next_button)

        toolbar.addWidget(self._stretch())

        # Die Themeauswahl steht nur, wenn die Themes eingeschaltet sind.
        # Beschriftung, Feld und Trenner haengen an derselben Sichtbarkeit -
        # sonst bliebe eine Beschriftung ohne Inhalt stehen.
        self._theme_label = QLabel("Theme:")
        self._theme_label_action = toolbar.addWidget(self._theme_label)
        self._theme_combo = QComboBox()
        self._theme_combo.setObjectName("ToolbarTheme")
        self._theme_combo.setToolTip("Theme wählen")
        self._theme_combo.setMinimumWidth(150)
        self._theme_combo.currentIndexChanged.connect(self._on_theme_chosen)
        self._theme_combo_action = toolbar.addWidget(self._theme_combo)
        # Trennt die Darstellung von der Suche - zwei Felder unmittelbar
        # nebeneinander lesen sich wie eines.
        self._theme_separator = toolbar.addSeparator()
        self._refresh_theme_combo()

        self._search = QLineEdit()
        self._search.setObjectName("ToolbarSearch")
        self._search.setPlaceholderText("Suchen ...")
        self._search.setClearButtonEnabled(True)
        self._search.setFixedWidth(240)
        self._search.textChanged.connect(self._on_search_changed)
        toolbar.addWidget(self._search)

    def _refresh_theme_combo(self) -> None:
        """Fuellt die Auswahl und setzt sie auf das aktive Theme.

        Sie steht nur, wenn die Themes eingeschaltet sind - sonst waere es
        ein Bedienelement ohne Wirkung.
        """
        from QAppFramework import (
            all_themes,
            current_theme,
            selectable_themes,
            short_theme_names,
            themes_enabled,
        )

        on = themes_enabled()
        for part in (self._theme_label_action, self._theme_combo_action, self._theme_separator):
            part.setVisible(on)
        for name in ("_theme_next_action", "_theme_prev_action"):
            kuerzel = getattr(self, name, None)
            if kuerzel is not None:
                kuerzel.setEnabled(on)
        if not on:
            return

        # Kurzname in der Leiste, Beschreibung als Hinweisfenster.
        long_names = selectable_themes(current_theme()) or all_themes()
        short = short_theme_names()

        # Waehrend des Fuellens keine Signale: sonst loeste jedes addItem
        # einen Themewechsel aus.
        self._theme_combo.blockSignals(True)
        try:
            self._theme_combo.clear()
            for key, label in long_names.items():
                self._theme_combo.addItem(short.get(key, label), key)
                self._theme_combo.setItemData(
                    self._theme_combo.count() - 1, label, Qt.ItemDataRole.ToolTipRole
                )
            self._theme_combo.setCurrentIndex(max(0, self._theme_combo.findData(current_theme())))
        finally:
            self._theme_combo.blockSignals(False)

    def _on_theme_chosen(self, index: int) -> None:
        """Uebernimmt die Wahl aus der Werkzeugleiste.

        Args:
            index:
                Zeile in der Liste. Unter null waehrend des Neuaufbaus.
        """
        if index < 0:
            return
        from QAppFramework import current_theme

        chosen = str(self._theme_combo.currentData() or "")
        if chosen != current_theme():
            self._apply_color_scheme(chosen)

    def _cycle_theme(self, step: int) -> None:
        """Schaltet ein Theme vor oder zurueck.

        Die Grundpalette ist der erste Eintrag der Runde, kein Sonderfall
        daneben: wer durchschaltet, kommt an ihr vorbei und wieder zu ihr.

        Args:
            step:
                1 fuer vorwaerts, -1 fuer rueckwaerts.
        """
        from QAppFramework import current_theme, selectable_themes, themes_enabled

        if not themes_enabled():
            return
        names = ["", *selectable_themes(current_theme())]
        now = current_theme()
        index = names.index(now) if now in names else 0
        self._apply_color_scheme(names[(index + step) % len(names)])

    def _apply_color_scheme(self, name: str) -> None:
        """Setzt ein Theme, merkt es sich und faerbt die Oberflaeche neu.

        Args:
            name:
                Der Theme-Name, oder "" fuer die Grundpalette.
        """
        from QAppFramework import all_themes

        set_color_scheme(name)
        self._settings.color_scheme = name
        self._settings.save()
        self._reapply_theme()
        self._refresh_theme_combo()
        self._log.write(f"Theme: {all_themes().get(name) or 'Standard'}")

    @staticmethod
    def _stretch() -> QWidget:
        """Dehnbarer Zwischenraum fuer die Toolbar."""
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        return spacer

    def _nav_button(self, icon: str, tooltip: str, slot: Callable[[], None]) -> QPushButton:
        """Baut einen Pfeilknopf fuer die Monatsnavigation - als echter Knopf."""
        button = QPushButton()
        button.setObjectName("MonthNavButton")
        button.setIcon(load_icon(icon, self._mode))
        button.setIconSize(QSize(16, 16))
        button.setToolTip(tooltip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(slot)
        return button

    def _focus_search(self) -> None:
        """Setzt den Eingabefokus ins Suchfeld der Toolbar."""
        self._search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self._search.selectAll()

    def _recolor_toolbar_extras(self) -> None:
        """Faerbt die Monatspfeile nach einem Themenwechsel neu ein."""
        self._prev_button.setIcon(load_icon("chevron-left", self._mode))
        self._next_button.setIcon(load_icon("chevron-right", self._mode))

    def _register_commands(self, registry: CommandRegistry) -> None:
        """Registriert das Verhalten hinter den Command-IDs der Menue-Definition."""
        add = registry.register
        add(Command("file.reload", run=self.reload_current))
        add(Command("file.manual_new", run=self.action_new_manual))
        add(Command("file.quit", run=self.close))
        add(Command("view.list", run=lambda: self._go_to_view(0),
                    is_checked=lambda: self._stack.currentIndex() == 0))
        add(Command("view.calendar", run=lambda: self._go_to_view(1),
                    is_checked=lambda: self._stack.currentIndex() == _MONTH_VIEW))
        add(Command("view.year", run=lambda: self._go_to_view(2),
                    is_checked=lambda: self._stack.currentIndex() == _YEAR_VIEW))
        add(Command("view.detail", run=self._show_detail_current))
        add(Command("view.group", run=lambda: self._on_group_toggled(not self._grouped),
                    is_checked=lambda: self._grouped))
        add(Command("view.log", run=self.toggle_log,
                    is_checked=lambda: self._log.isVisible()))
        add(Command("view.anonymize", run=self._toggle_anonymize,
                    is_checked=lambda: self._anonymize))
        add(Command("view.forecast", run=self.toggle_forecast,
                    is_checked=lambda: self._forecast_plan is not None))
        add(Command("view.theme", run=self._toggle_theme))
        add(Command("export.file", run=self.export_file))
        add(Command("export.print", run=self.print_preview))
        add(Command("tools.ticket_report", run=self.open_ticket_report))
        add(Command("settings.open", run=self.open_settings))
        add(Command("help.about", run=self.open_about))

    def _go_to_view(self, position: int) -> None:
        """Wechselt die Ansicht ueber den Reiter (loest _on_view_changed aus)."""
        self._tabs.setCurrentIndex(position)

    def _menu_icon(self, token: str) -> QIcon:
        """Laedt ein mdi6-Icon fuer das Menue in der Strichfarbe des Themes."""
        with contextlib.suppress(Exception):
            icon = qta.icon(token, color=palette_for(self._mode).text_secondary)
            if isinstance(icon, QIcon):
                return icon
        return QIcon()

    def _recolor_menu_icons(self) -> None:
        """Faerbt die Menue-/Toolbar-Icons nach einem Theme-Wechsel neu ein."""
        for node in self._menu_definition.menubar.walk():
            if node.icon and node.command:
                action = self._commands.get(node.command).action
                if action is not None:
                    action.setIcon(self._menu_icon(node.icon))

    def _build_table(self) -> QTableView:
        """Baut die Liste der Eintraege."""
        table = QTableView()
        table.setModel(self._proxy)
        table.setSortingEnabled(True)
        table.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(34)
        table.setFrameShape(QTableView.Shape.NoFrame)

        header = table.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsMovable(True)
        self._apply_column_layout(table, self._model)
        header.sectionResized.connect(
            lambda index, _old, new: self._on_section_resized(self._model, index, new)
        )
        # Auf Viewport-Groessenaenderung reagieren, um die Beschreibung zu fuellen.
        table.viewport().installEventFilter(self)

        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self._on_table_context_menu)

        table.selectionModel().currentRowChanged.connect(self._on_row_changed)
        table.doubleClicked.connect(self._on_row_activated)

        # Hebt den aktuellen Suchbegriff in den Zellen hervor.
        self._cell_delegate = CellDelegate(table)
        table.setItemDelegate(self._cell_delegate)

        self._table = table
        return table

    def _build_tree(self) -> QTreeView:
        """Baut die nach Tag gruppierte Ansicht (auf-/zuklappbar)."""
        tree = QTreeView()
        tree.setModel(self._tree_proxy)
        tree.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        tree.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
        )
        tree.setAlternatingRowColors(True)
        tree.setUniformRowHeights(True)
        tree.setRootIsDecorated(True)
        tree.setSortingEnabled(False)
        tree.setWordWrap(False)
        tree.setFrameShape(QTreeView.Shape.NoFrame)
        # Derselbe Delegate wie die flache Liste - hebt den Suchbegriff hervor.
        tree.setItemDelegate(self._cell_delegate)

        header = tree.header()
        header.setHighlightSections(False)
        header.setSectionsMovable(True)
        self._apply_column_layout(tree, self._tree_model)
        header.sectionResized.connect(
            lambda index, _old, new: self._on_section_resized(self._tree_model, index, new)
        )
        tree.viewport().installEventFilter(self)

        tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        tree.customContextMenuRequested.connect(self._on_tree_context_menu)
        tree.selectionModel().currentRowChanged.connect(self._on_row_changed)
        tree.doubleClicked.connect(self._on_row_activated)
        self._tree = tree
        return tree

    @staticmethod
    def _header_of(view: QTableView | QTreeView) -> QHeaderView:
        """Liefert den horizontalen Kopf einer Tabelle bzw. eines Baums."""
        return view.horizontalHeader() if isinstance(view, QTableView) else view.header()

    def _apply_column_layout(self, view: QTableView | QTreeView, model: TimesheetModel | TimesheetTreeModel) -> None:
        """Macht alle Spalten frei ziehbar und setzt ihre Breiten.

        Jede Spalte ist Interactive - also vom Nutzer ziehbar, auch die
        Beschreibung. Die letzte Spalte wird nicht zwangsgestreckt (das haette
        sie fixiert). Gespeicherte Nutzerbreiten (nach Spaltenschluessel) gehen
        den Vorgaben vor. Anschliessend fuellt die Beschreibungs-Spalte die freie
        Restbreite, bleibt dabei aber ziehbar.
        """
        header = self._header_of(view)
        header.setStretchLastSection(False)
        keys = model.column_keys()
        self._adjusting_columns = True
        try:
            for section in range(model.columnCount()):
                header.setSectionResizeMode(section, QHeaderView.ResizeMode.Interactive)
                saved = self._settings.column_widths.get(keys[section]) if section < len(keys) else None
                view.setColumnWidth(section, saved if saved and saved > 0 else model.column_width(section))
        finally:
            self._adjusting_columns = False
        self._fill_description(view, model)

    def _fill_description(self, view: QTableView | QTreeView, model: TimesheetModel | TimesheetTreeModel) -> None:
        """Gibt der Beschreibungs-Spalte die freie Restbreite der Ansicht.

        Eine vom Nutzer gezogene Breite ist die Untergrenze, sonst die Vorgabe.
        Frueher schaltete eine gezogene Breite das Fuellen ganz ab. Seit die
        Vorschau erst mit einem gewaehlten Ticket erscheint, blieb dann rechts
        ein leerer Streifen stehen (Michael, 27.10.2026).
        """
        stretch = model.stretch_column()
        if stretch < 0:
            return
        keys = model.column_keys()
        saved = self._settings.column_widths.get(keys[stretch]) if stretch < len(keys) else None
        floor = saved if saved and saved > 0 else model.column_width(stretch)
        used = sum(view.columnWidth(s) for s in range(model.columnCount()) if s != stretch)
        target = max(floor, view.viewport().width() - used)
        if view.columnWidth(stretch) == target:
            return
        self._adjusting_columns = True
        try:
            view.setColumnWidth(stretch, target)
        finally:
            self._adjusting_columns = False

    def _on_section_resized(
        self, model: TimesheetModel | TimesheetTreeModel, index: int, width: int
    ) -> None:
        """Merkt eine vom Nutzer gezogene Spaltenbreite (nach Spaltenschluessel)."""
        if self._adjusting_columns or width <= 0:
            return
        keys = model.column_keys()
        if 0 <= index < len(keys):
            self._settings.column_widths[keys[index]] = width

    def _apply_column_settings(self) -> None:
        """Uebernimmt die Spalten-Konfiguration aus den Einstellungen in beide Ansichten."""
        self._model.set_columns(self._settings.export_columns, self._settings.default_customer)
        self._tree_model.set_columns(self._settings.export_columns, self._settings.default_customer)
        self._apply_column_layout(self._table, self._model)
        self._apply_column_layout(self._tree, self._tree_model)

    def _on_search_changed(self, text: str) -> None:
        """Filtert beide Ansichten und hebt den Suchbegriff in den Zellen hervor."""
        self._proxy.setFilterFixedString(text)
        self._tree_proxy.setFilterFixedString(text)
        self._cell_delegate.set_needle(text)
        # Neu zeichnen, damit die Hervorhebung sofort erscheint bzw. verschwindet.
        self._table.viewport().update()
        self._tree.viewport().update()
        # Bei aktiver Suche die Gruppen aufklappen, damit Treffer sichtbar sind.
        if self._grouped and text:
            self._tree.expandAll()
        # Die Suche gilt fuer die gerade sichtbare Ansicht - auch fuer die
        # Ticket-Reiter. Beide werden gesetzt, damit der Filter beim
        # Reiterwechsel nicht ueberraschend verschwindet.
        self._assigned_board.set_search(text)
        self._relevant_board.set_search(text)
        self._team_board.set_search(text)

    def _build_empty_state(self) -> QWidget:
        """Zustand ohne Daten - formatfuellendes Hintergrundbild, Inhalt in einer Karte.

        Das Bild fuellt die gesamte Flaeche (cover, nie verzerrt), der erklaerende
        Text steht in einer lesbaren Karte darueber. Ist kein Bild hinterlegt,
        bleibt der Theme-Hintergrund und die Karte traegt das App-Icon.
        """
        images_dir = Path(__file__).resolve().parent.parent / "resources" / "images"
        hero_path = next(
            (images_dir / name for name in ("hero.jpg", "hero.png", "hero.jpeg") if (images_dir / name).is_file()),
            None,
        )
        page = HeroBackground(hero_path)

        outer = QVBoxLayout(page)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("EmptyCard")
        layout = QVBoxLayout(card)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(44, 34, 44, 34)
        layout.setSpacing(10)

        # App-Icon nur ohne Hintergrundbild - das Bild traegt die Marke sonst selbst.
        if not page.has_image():
            icon = app_icon()
            if not icon.isNull():
                icon_label = QLabel()
                icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                icon_label.setPixmap(icon.pixmap(72, 72))
                layout.addWidget(icon_label)

        self._empty_title = QLabel("Noch keine Daten")
        self._empty_title.setObjectName("EmptyTitle")
        self._empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._empty_title)

        self._empty_text = QLabel("Hinterlege zuerst Deinen Jira-Zugang in den Einstellungen.")
        self._empty_text.setObjectName("EmptyText")
        self._empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._empty_text)
        layout.addSpacing(6)

        self._empty_button = QPushButton("Einstellungen öffnen")
        self._empty_button.setProperty("variant", "primary")
        self._empty_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._empty_button.setFixedWidth(200)
        self._empty_button.clicked.connect(self._on_empty_button)
        layout.addWidget(self._empty_button, 0, Qt.AlignmentFlag.AlignHCenter)

        outer.addWidget(card, 0, Qt.AlignmentFlag.AlignCenter)
        return page

    def _placeholder(self, title: str, text: str) -> QWidget:
        """Leerzustand fuer noch nicht gebaute Ansichten."""
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(6)

        heading = QLabel(title)
        heading.setObjectName("EmptyTitle")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(heading)

        body = QLabel(text)
        body.setObjectName("EmptyText")
        body.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(body)
        return page

    def _install_shortcuts(self) -> None:
        """Standardtasten statt der Einzelbuchstaben aus der TUI.

        Hier stehen nur Tasten ohne Menueeintrag. F5, Strg+N, Strg+Q, Strg+E,
        Strg+P, Strg+, und F1 traegt die Menueaktion aus menu.json. Ein
        zweiter QShortcut auf derselben Taste macht sie mehrdeutig, und Qt
        loest dann gar nichts aus (bis v0.12.0 so ausgeliefert).
        """
        QShortcut(QKeySequence.StandardKey.Find, self, self._focus_search)
        QShortcut(QKeySequence("Ctrl+L"), self, self.toggle_log)
        # Zoom wie im Browser: Ctrl++ / Ctrl+- / Ctrl+0.
        QShortcut(QKeySequence.StandardKey.ZoomIn, self, lambda: self._zoom(1))
        QShortcut(QKeySequence("Ctrl+="), self, lambda: self._zoom(1))
        QShortcut(QKeySequence.StandardKey.ZoomOut, self, lambda: self._zoom(-1))
        QShortcut(QKeySequence("Ctrl+0"), self, self._zoom_reset)
        # Durchschalten der Themes. Ruht, solange sie abgeschaltet sind -
        # ein Kurzbefehl, der etwas Unsichtbares umschaltet, ist schlimmer
        # als keiner.
        self._theme_next_action = QShortcut(QKeySequence("Ctrl+T"), self, lambda: self._cycle_theme(1))
        self._theme_prev_action = QShortcut(
            QKeySequence("Ctrl+Shift+T"), self, lambda: self._cycle_theme(-1)
        )

    # --- Inhalte --------------------------------------------------------

    def _apply_manual_color(self) -> None:
        """Setzt die Einfaerbung manueller Eintraege in beiden Listenmodellen.

        Die Farbe kommt aus den Einstellungen; ist die Hervorhebung
        abgeschaltet, faerbt None die Zeilen wieder normal ein.
        """
        color: QColor | None = None
        if self._settings.mark_manual_entries:
            color = QColor(f"#{normalize_color(self._settings.manual_entry_color)}")
        self._model.set_manual_color(color)
        self._tree_model.set_manual_color(color)
        # Die Monatsansicht faerbt die Ticketzeilen manueller Eintraege genauso.
        if hasattr(self, "_calendar"):
            self._calendar.set_manual_color(color)

    def _apply_day_total_colors(self) -> None:
        """Setzt die Soll-Ist-Ampel der Tagessummen in beiden Listenmodellen.

        Ueber der Soll-Stundenzahl gruen, darunter rot. Ist die Faerbung
        abgeschaltet, faerbt None die Summen wieder normal ein.
        """
        over_hex = under_hex = None
        over: QColor | None = None
        under: QColor | None = None
        if self._settings.color_day_totals:
            over_hex = normalize_color(self._settings.day_over_color)
            under_hex = normalize_color(self._settings.day_under_color)
            over = QColor(f"#{over_hex}")
            under = QColor(f"#{under_hex}")
        target = self._settings.hours_per_day
        self._model.set_day_total_colors(over, under, target)
        self._tree_model.set_day_total_colors(over, under, target)
        # Dieselbe Ampel faerbt den Ist-Wert in der Summenleiste (Ist vs. Soll).
        if hasattr(self, "_summary"):
            self._summary.set_day_colors(over_hex, under_hex)

    def set_timesheet(self, timesheet: Timesheet | None) -> None:
        """Uebernimmt einen Stundenzettel in alle Ansichten.

        Die echten Daten werden festgehalten; angezeigt wird bei aktivem
        Screenshot-Modus die anonymisierte Kopie.
        """
        # Buchungsart eintragen, solange die echten Ticketnummern da sind -
        # der Screenshot-Modus ersetzt sie, die Art reist im Feld mit.
        if timesheet is not None:
            self._booking_resolver().assign(timesheet.days)
        self._real_ts = timesheet
        timesheet = self._display_ts(timesheet)
        self._timesheet = timesheet
        categories = self._settings.booking_categories
        self._model.set_categories(categories)
        self._tree_model.set_categories(categories)
        self._calendar.set_categories(categories)
        self._model.set_timesheet(timesheet)
        self._tree_model.set_timesheet(timesheet)
        self._apply_group_state()
        self._calendar.set_month(
            self._year, self._month, timesheet, self._settings.federal_state, self._settings.hours_per_day
        )
        self._update_year_view(timesheet)
        self._apply_forecast()
        self._current_entry = None

        has_rows = self._model.rowCount() > 0
        self._list_stack.setCurrentIndex(self._list_page(has_rows))
        if not has_rows:
            self._update_empty_state()

        self._update_period_labels()

    def _list_page(self, has_rows: bool) -> int:
        """Waehlt die Seite des Listen-Stacks: leer (0), flach (1) oder gruppiert (2)."""
        if not has_rows:
            return 0
        return 2 if self._grouped else 1

    def _on_group_toggled(self, grouped: bool) -> None:
        """Schaltet zwischen flacher und nach Tag gruppierter Ansicht um."""
        self._grouped = grouped
        self._qsettings.setValue("grouped", grouped)
        if grouped:
            self._apply_group_state()
        self._list_stack.setCurrentIndex(self._list_page(self._model.rowCount() > 0))

    def _apply_group_state(self) -> None:
        """Klappt die gruppierte Ansicht gemaess gemerktem Zustand auf oder zu."""
        if self._groups_collapsed:
            self._tree.collapseAll()
        else:
            self._tree.expandAll()

    def _toggle_group_state(self) -> None:
        """Kippt zwischen Alle-aufklappen und Alle-zuklappen und merkt sich das."""
        self._groups_collapsed = not self._groups_collapsed
        self._qsettings.setValue("groups_collapsed", self._groups_collapsed)
        self._apply_group_state()

    def _refresh_summary_bar(self) -> None:
        """Fuellt die Summenleiste passend zur aktiven Ansicht."""
        view = self._stack.currentIndex()
        mode = _BOARD_MODES.get(view)
        if mode is not None:
            self._summary_board(self._board_view(mode), mode)
        elif view == _MONTH_VIEW:
            self._summary_calendar()
        elif view == _YEAR_VIEW:
            self._summary_year()
        else:
            self._summary_list()

    def _summary_board(self, view: TicketBoardView, mode: str) -> None:
        """Ticket-Ansicht: die Zahlen, die eine Entscheidung tragen.

        Bewusst nicht die Summen der Stundenliste - Ist, Soll und Umsatz
        haben mit einer Ticketliste nichts zu tun und waren dort schlicht
        falsch.

        Args:
            view:
                Die anzuzeigende Ansicht.
            mode:
                Welche der beiden Ansichten es ist.
        """
        board = view.board
        if board is None:
            self._summary.clear()
            return

        def zahl(marker: Marker) -> int:
            return len(board.with_marker(marker))

        backlog = sum(g.count for g in board.groups if g.role is Role.BACKLOG)
        segments = [SummarySegment("Tickets", str(board.count))]

        shame = zahl(Marker.PILE_OF_SHAME)
        if mode == MODE_ASSIGNED:
            segments.append(
                SummarySegment(
                    "Pile of Shame",
                    str(shame),
                    # Nur einfaerben, wenn es etwas zu faerben gibt - eine
                    # rote Null ist ein Fehlalarm.
                    _SHAME_COLOR if shame else None,
                    "Status behauptet Aktivität, aber weder Änderung noch gebuchte Stunde.",
                )
            )
        segments += [
            SummarySegment("Rückgabe", str(zahl(Marker.HANDBACK)),
                           tooltip="Ausgeliefert, fremder Autor - gehört zurückgegeben."),
            SummarySegment("Nachhaken", str(zahl(Marker.ACCEPTANCE)),
                           tooltip="Wartet auf Freigabe durch jemand anderen."),
            SummarySegment("Backlog", str(backlog), tooltip="Bereit zum Ziehen."),
        ]

        oldest = max((t.idle_workdays for t in board.tickets), default=0.0)
        segments.append(
            SummarySegment("Älteste", f"{oldest:.0f} AT",
                           tooltip="Arbeitstage seit der letzten Änderung.")
        )
        if mode == MODE_RELEVANT and self._settings.board_window_days > 0:
            segments.append(
                SummarySegment("Fenster", f"{self._settings.board_window_days} Tage")
            )
        if board.unknown_status:
            # Sichtbar, aber knapp: die Namen stehen im Hinweis unter der Maus.
            segments.append(
                SummarySegment(
                    "ohne Zuordnung",
                    str(len(board.unknown_status)),
                    tooltip="Status ohne Rollenzuordnung: "
                    + ", ".join(board.unknown_status)
                    + "\nZuordnen unter Einstellungen -> Tickets.",
                )
            )
        self._summary.show_board(segments)

    def _summary_list(self) -> None:
        """Liste: volle Summenleiste, Fortschritt Ist gegen Soll des Zeitraums."""
        if self._timesheet is None:
            self._summary.clear()
            return
        target_workdays = HolidayService(self._settings.federal_state).count_workdays(
            self._timesheet.date_from, self._timesheet.date_to
        )
        extra = None
        if self._forecast_plan is not None:
            first, last = self._timesheet.date_from, self._timesheet.date_to
            rest = self._rest_between(first, last)
            # Kompakt: die Liste traegt schon acht Abschnitte.
            split = summarize(self._timesheet.days, self._settings.booking_categories, self._settings.hourly_rate)
            extra = forecast_segments(
                self._timesheet.work_hours + rest,
                self._settings.hourly_rate,
                compact=True,
                extra_amount=split.special_amount + self._booking_rest_amount(first, last),
            )
        self._summary.show_list(self._timesheet, self._settings, target_workdays, extra)

    def _summary_calendar(self) -> None:
        """Monat: gebuchte Arbeitstage und Ist/Soll des Monats.

        "Fehlt" zaehlt nur vergangene Arbeitstage ohne Buchung - fuer heute und
        die kommenden Tage kann noch nichts fehlen.
        """
        cells = self._calendar.cells
        workdays = [cell for cell in cells if cell.in_month and cell.is_workday]
        booked = [cell for cell in workdays if cell.hours > 0]
        total_hours = sum(cell.hours for cell in cells if cell.in_month)
        target_hours = len(workdays) * self._settings.hours_per_day
        totals = self._month_booking_totals()
        extra: list[SummarySegment] = booking_segments(totals, self._settings.hourly_rate)
        if self._forecast_plan is not None:
            rest = rest_in_month(self._forecast, self._booked_by_day(), self._year, self._month)
            first = date(self._year, self._month, 1)
            last = date(self._year, self._month, calendar.monthrange(self._year, self._month)[1])
            extra += forecast_segments(
                total_hours + rest,
                self._settings.hourly_rate,
                extra_amount=sum(t.amount for t in totals) + self._booking_rest_amount(first, last),
            )
        self._summary.show_calendar(
            len(booked), len(workdays), total_hours, target_hours, len(self._calendar.missing_workdays()), extra
        )

    def _summary_year(self) -> None:
        """Jahr: Ist/Soll/Verbleibend/Prognose, manueller Anteil und Umsatz-Summen."""
        summary = self._year_view.summary
        manual = sum(self._year_manual.values())
        self._summary.show_year(
            summary.actual,
            summary.target,
            summary.forecast,
            manual=manual,
            hourly_rate=self._settings.hourly_rate,
            vat_rate=self._settings.vat_rate,
            extra=(
                forecast_segments(
                    summary.actual + self._year_view.total_plan,
                    self._settings.hourly_rate,
                    compact=True,
                    extra_amount=self._year_view.total_booking_amount
                    + self._booking_rest_amount(date(self._year, 1, 1), date(self._year, 12, 31)),
                )
                if self._forecast_plan is not None
                else None
            ),
            booking=self._year_view.booking_totals,
        )

    # --- Planungsmodus ---------------------------------------------------

    def toggle_forecast(self) -> None:
        """Schaltet den Planungsmodus um: aktiv heisst ausschalten, sonst Dialog.

        Beim Ausschalten bleibt die Planung als Vorgabe fuer den naechsten Dialog
        erhalten. Gespeichert wird nichts.
        """
        if self._forecast_plan is not None:
            self._forecast_last = self._forecast_plan
            self._forecast_plan = None
            self._apply_forecast()
            self._log.write("Forecast entfernt.")
            self._commands.refresh("view.forecast")
            return
        dialog = ForecastDialog(parent=self, **self._forecast_defaults())
        if dialog.exec() == ForecastDialog.DialogCode.Accepted:
            plan = dialog.result_plan()
            if plan is not None:
                self.set_forecast_plan(plan)
        # Abbrechen: die QAction hat ihren Haken beim Klick schon umgestellt.
        self._commands.refresh("view.forecast")

    def _forecast_defaults(self) -> dict[str, Any]:
        """Vorgaben des Dialogs: die letzte Planung, sonst heute bis Monatsende."""
        last = self._forecast_last
        if last is not None:
            return {
                "start": max(date.today(), last.start),
                "end": last.end,
                "hours_per_day": last.hours_per_day,
                "last_day_hours": last.last_day_hours,
                "categories": self._settings.booking_categories,
                "booking": last.booking,
                "availability_per_day": self._settings.hours_per_day,
            }
        first = date(self._year, self._month, 1)
        month_end = date(self._year, self._month, calendar.monthrange(self._year, self._month)[1])
        start = max(date.today(), first)
        return {
            "start": start,
            "end": max(start, month_end),
            "hours_per_day": self._settings.hours_per_day,
            "last_day_hours": None,
            "categories": self._settings.booking_categories,
            "booking": None,
            "availability_per_day": self._settings.hours_per_day,
        }

    def set_forecast_plan(self, plan: ForecastPlan) -> None:
        """Uebernimmt eine Planung und zeigt sie in allen Ansichten.

        Liegt kein Arbeitstag ab heute im Zeitraum, bleibt der Modus aus und
        eine Meldung sagt warum - sonst haette der Klick keine sichtbare Wirkung.
        """
        holidays = HolidayService(self._settings.federal_state)
        has_booking = plan.booking is not None and bool(build_booking_forecast(plan.booking, date.today()))
        if not build_forecast(plan, holidays.is_workday, date.today()) and not has_booking:
            self._forecast_last = plan
            self._log.write("Forecast: kein Arbeitstag ab heute im gewählten Zeitraum.", Level.WARNING)
            self.show_toast("Kein Arbeitstag ab heute im gewählten Zeitraum.")
            return
        self._forecast_plan = plan
        self._apply_forecast()
        rest = round(sum(open_rest(h, self._booked_by_day().get(d, 0.0)) for d, h in self._forecast.items()), 2)
        self._log.write(
            f"Forecast {plan.start:%d.%m.%Y} bis {plan.end:%d.%m.%Y}: {len(self._forecast)} Arbeitstage, "
            f"noch {format_number(rest)} h offen"
        )
        category = self._planned_category()
        booking_plan = self._booking_forecast()
        if category is not None and booking_plan:
            booking_rest = round(
                sum(open_rest(h, self._booking_booked_by_day().get(d, 0.0)) for d, h in booking_plan.items()), 2
            )
            self._log.write(
                f"Zusätzlich geplant: {category.label} an {len(booking_plan)} Tagen, "
                f"{format_number(booking_rest)} h verfügbar, "
                f"{format_number(booking_rest * category.factor)} h abgerechnet"
            )
        self._commands.refresh("view.forecast")

    # --- Buchungsarten --------------------------------------------------

    def _booking_resolver(self) -> BookingResolver:
        """Zuordnung der Buchungsarten nach den aktuellen Einstellungen."""
        return BookingResolver(self._settings.booking_categories, self._settings.ticket_categories)

    def _booking_fingerprint(self) -> tuple[object, ...]:
        """Alles, was die Buchungsart eines Eintrags oder ihre Anzeige bestimmt."""
        return (
            tuple(self._settings.booking_categories),
            tuple(sorted(self._settings.ticket_categories.items())),
        )

    def _apply_booking_categories(self) -> None:
        """Ordnet Monat und Jahr neu zu und zeichnet alle Ansichten neu."""
        if self._real_ts is not None:
            self.set_timesheet(self._real_ts)
        if self._year_ts is not None and self._year_loaded_for == self._year:
            self._booking_resolver().assign(self._year_ts.days)
            self._aggregate_year(self._display_ts(self._year_ts))
        self._refresh_summary_bar()

    def _booking_by_month(self, entries: list[WorklogEntry]) -> dict[int, tuple[CategoryTotal, ...]]:
        """Summen der Buchungsarten je Monat aus Eintraegen mit eingetragener Art."""
        by_month: dict[int, list[WorklogEntry]] = {}
        for entry in entries:
            by_month.setdefault(entry.date.month, []).append(entry)
        categories = self._settings.booking_categories
        rate = self._settings.hourly_rate
        return {
            month: summarize(group_by_day(month_entries), categories, rate).totals
            for month, month_entries in by_month.items()
        }

    def _month_booking_totals(self) -> tuple[CategoryTotal, ...]:
        """Summen der Buchungsarten im angezeigten Monat."""
        if self._timesheet is None:
            return ()
        return summarize(self._timesheet.days, self._settings.booking_categories, self._settings.hourly_rate).totals

    def _planned_category(self) -> BookingCategory | None:
        """Buchungsart der Zusatzplanung, None ohne Zusatzplanung."""
        plan = self._forecast_plan
        if plan is None or plan.booking is None:
            return None
        return next((c for c in self._settings.booking_categories if c.key == plan.booking.category), None)

    def _booking_forecast(self) -> dict[date, float]:
        """Geplante tatsaechliche Zeit der Zusatzplanung je Tag."""
        plan = self._forecast_plan
        if plan is None or plan.booking is None or self._planned_category() is None:
            return {}
        return build_booking_forecast(plan.booking, date.today())

    def _booking_booked_by_day(self) -> dict[date, float]:
        """Schon gebuchte tatsaechliche Zeit der geplanten Buchungsart je Tag."""
        category = self._planned_category()
        if category is None:
            return {}
        booked: dict[date, float] = {}
        for source in (self._year_ts, self._real_ts):
            if source is None:
                continue
            per_day: dict[date, float] = {}
            for entry in source.all_entries:
                if entry.category == category.key:
                    per_day[entry.date] = per_day.get(entry.date, 0.0) + entry.hours
            # Der Monats-Zettel ist der frischere und geht vor.
            booked.update({d: category.actual_hours(h) for d, h in per_day.items()})
        return booked

    def _booking_rest_amount(self, first: date, last: date) -> float:
        """Betrag der noch offenen Zusatzplanung zwischen zwei Tagen (einschliesslich)."""
        category = self._planned_category()
        if category is None:
            return 0.0
        booked = self._booking_booked_by_day()
        rest = sum(
            open_rest(hours, booked.get(day, 0.0))
            for day, hours in self._booking_forecast().items()
            if first <= day <= last
        )
        return round(category.amount_for_actual(rest, self._settings.hourly_rate), 2)

    def _booked_by_day(self) -> dict[date, float]:
        """Gebuchte Stunden je Tag aus dem Jahres- und dem Monats-Zettel.

        Der Monats-Zettel ist der frischere und geht vor.
        """
        booked: dict[date, float] = {}
        # Nur normale Arbeit - die Arbeitsplanung fuellt nicht mit Rufbereitschaft auf.
        if self._year_ts is not None:
            for entry in self._year_ts.all_entries:
                if not entry.category:
                    booked[entry.date] = booked.get(entry.date, 0.0) + entry.hours
        if self._real_ts is not None:
            month: dict[date, float] = {}
            for entry in self._real_ts.all_entries:
                if not entry.category:
                    month[entry.date] = month.get(entry.date, 0.0) + entry.hours
            first, last = self._real_ts.date_from, self._real_ts.date_to
            booked = {d: h for d, h in booked.items() if not first <= d <= last}
            booked.update(month)
        return booked

    def _rest_between(self, first: date, last: date) -> float:
        """Offener Rest der Planung zwischen zwei Tagen (einschliesslich)."""
        booked = self._booked_by_day()
        return round(
            sum(open_rest(h, booked.get(d, 0.0)) for d, h in self._forecast.items() if first <= d <= last), 2
        )

    def _apply_forecast(self) -> None:
        """Verteilt die Planung auf Monat, Jahr, beide Listen und die Summenleiste."""
        plan = self._forecast_plan
        holidays = HolidayService(self._settings.federal_state)
        self._forecast = build_forecast(plan, holidays.is_workday, date.today()) if plan else {}
        color = QColor(palette_for(self._mode).accent)
        self._model.set_plan_color(color)
        self._tree_model.set_plan_color(color)
        self._model.set_forecast(self._forecast)
        self._tree_model.set_forecast(self._forecast)
        self._apply_group_state()
        self._calendar.set_forecast(self._forecast)
        category = self._planned_category()
        self._calendar.set_booking_forecast(
            {d: (category, h) for d, h in self._booking_forecast().items()} if category is not None else {}
        )
        booked = self._booked_by_day()
        self._year_view.set_plan(
            {month: rest_in_month(self._forecast, booked, self._year, month) for month in range(1, 13)}
        )
        self._refresh_summary_bar()

    # --- Manuelle Zeiten -----------------------------------------------

    def _entry_menu(self, entry: WorklogEntry | None, day: date | None) -> QMenu:
        """Baut das Rechtsklick-Menue fuer eine Zeile (Eintrag oder Tag)."""
        menu = QMenu(self)

        if entry is not None:
            detail_action = menu.addAction(t("menu.details"))
            detail_action.triggered.connect(lambda _checked=False, e=entry: self._show_detail(e))

        if entry is not None and entry.ticket and self._settings.jira_host:
            open_action = menu.addAction(t("menu.open_ticket"))
            open_action.triggered.connect(lambda _checked=False, e=entry: self._open_ticket(e))

        if entry is not None and entry.ticket and self._settings.jira_host and self._settings.jira_token:
            report_action = menu.addAction(t("menu.ticket_report"))
            report_action.triggered.connect(
                lambda _checked=False, e=entry: self.open_ticket_report(e.ticket)
            )

        if entry is not None:
            menu.addSeparator()

        new_action = menu.addAction(t("menu.manual_new"))
        new_action.triggered.connect(lambda _checked=False, d=day: self.action_new_manual(d))

        if entry is not None and entry.manual and entry.manual_id > 0:
            edit_action = menu.addAction(t("menu.manual_edit"))
            edit_action.triggered.connect(lambda _checked=False, e=entry: self._edit_manual(e))
            delete_action = menu.addAction(t("menu.manual_delete"))
            delete_action.triggered.connect(lambda _checked=False, e=entry: self._delete_manual(e))

        return menu

    def _on_table_context_menu(self, pos: QPoint) -> None:
        """Rechtsklick-Menue der flachen Liste an der Mausposition."""
        entry = self._entry_at_pos(pos)
        index = self._table.indexAt(pos)
        day = self._model.day_at(self._proxy.mapToSource(index).row()) if index.isValid() else None
        self._entry_menu(entry, day).exec(self._table.viewport().mapToGlobal(pos))

    def _on_tree_context_menu(self, pos: QPoint) -> None:
        """Rechtsklick-Menue der gruppierten Ansicht (auch auf Gruppenzeilen)."""
        source = self._tree_proxy.mapToSource(self._tree.indexAt(pos))
        entry = self._tree_model.entry_at_index(source)
        day = self._tree_model.day_at_index(source)
        menu = self._entry_menu(entry, day)
        menu.addSeparator()
        toggle = menu.addAction("Alle aufklappen" if self._groups_collapsed else "Alle zuklappen")
        toggle.triggered.connect(lambda _checked=False: self._toggle_group_state())
        menu.exec(self._tree.viewport().mapToGlobal(pos))

    def _entry_at_pos(self, pos: QPoint) -> WorklogEntry | None:
        """Liefert den Eintrag unter der Mausposition (oder None)."""
        index = self._table.indexAt(pos)
        if not index.isValid():
            return None
        source = self._proxy.mapToSource(index)
        return self._model.entry_at(source.row())

    def action_new_manual(self, default_date: date | None = None) -> None:
        """Oeffnet den Dialog fuer einen neuen manuellen Eintrag."""
        start = default_date if isinstance(default_date, date) else self._default_manual_date()
        dialog = ManualEntryDialog(
            customers=self._customer_options(),
            default_customer=self._settings.default_customer,
            default_date=start,
            categories=self._settings.booking_categories,
            parent=self,
        )
        if dialog.exec() != int(ManualEntryDialog.DialogCode.Accepted):
            return
        entry = dialog.result_entry()
        if entry is None:
            return
        with ManualEntryService() as service:
            saved = service.add(entry)
        if saved > 0:
            self._set_status("Manueller Eintrag gespeichert.")
            self._reload_after_manual()

    def _edit_manual(self, entry: WorklogEntry) -> None:
        """Oeffnet den Dialog zum Bearbeiten eines manuellen Eintrags."""
        with ManualEntryService() as service:
            current = service.get(entry.manual_id)
        if current is None:
            self._set_status("Manueller Eintrag nicht gefunden.", "error")
            return
        dialog = ManualEntryDialog(
            customers=self._customer_options(),
            default_customer=self._settings.default_customer,
            entry=current,
            categories=self._settings.booking_categories,
            parent=self,
        )
        if dialog.exec() != int(ManualEntryDialog.DialogCode.Accepted):
            return
        updated = dialog.result_entry()
        if updated is None:
            return
        with ManualEntryService() as service:
            service.update(updated)
        self._set_status("Manueller Eintrag geändert.")
        self._reload_after_manual()

    def _delete_manual(self, entry: WorklogEntry) -> None:
        """Loescht einen manuellen Eintrag nach Rueckfrage."""
        answer = QMessageBox.question(
            self,
            "Löschen",
            f"Manuellen Eintrag vom {entry.date:%d.%m.%Y} ({entry.hours:.2f} h) löschen?".replace(".", ",", 1),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        with ManualEntryService() as service:
            service.delete(entry.manual_id)
        self._set_status("Manueller Eintrag gelöscht.")
        self._reload_after_manual()

    def _reload_after_manual(self) -> None:
        """Laedt den Monat neu, damit die manuellen Zeiten neu eingemischt werden."""
        self.load_month()

    def _persist_inline_edit(self, entry: WorklogEntry) -> None:
        """Speichert eine Inline-Aenderung an einem manuellen Eintrag.

        Der Eintrag im Speicher ist bereits geaendert; hier wird der zugehoerige
        Datensatz aktualisiert und die Ansicht aus dem geaenderten Stundenzettel
        neu aufgebaut (Tagessummen, Gruppen und Summenleiste ziehen nach). Ein
        erneuter Jira-Abruf ist dafuer nicht noetig.
        """
        if not entry.manual or entry.manual_id <= 0:
            return
        with ManualEntryService() as service:
            current = service.get(entry.manual_id)
            if current is None:
                self._set_status("Manueller Eintrag nicht gefunden.", "error")
                return
            current.summary = entry.summary
            current.hours = entry.hours
            service.update(current)
        self._set_status("Manueller Eintrag geändert.")
        if self._timesheet is not None:
            self.set_timesheet(self._timesheet)

    def _default_manual_date(self) -> date:
        """Vorbelegtes Datum: heute im aktuellen Monat, sonst der Monatserste."""
        today = date.today()
        if today.year == self._year and today.month == self._month:
            return today
        return date(self._year, self._month, 1)

    def _customer_options(self) -> list[str]:
        """Kundenliste fuer den Dialog: Einstellungen + bereits benutzte."""
        options = list(self._settings.customers)
        default = self._settings.default_customer
        if default and default not in options:
            options.insert(0, default)
        with ManualEntryService() as service:
            for name in service.distinct_customers():
                if name not in options:
                    options.append(name)
        return options

    def _open_ticket(self, entry: WorklogEntry) -> None:
        """Oeffnet das Ticket im Standardbrowser."""
        host = self._display_host().rstrip("/")
        if host and entry.ticket:
            webbrowser.open(f"{host}/browse/{entry.ticket}")

    def _update_period_labels(self) -> None:
        """Setzt den Monatstitel in der Toolbar."""
        self._month_label.setText(f"{_month_name(self._month)} {self._year}")

    def _update_empty_state(self) -> None:
        """Passt den Leerzustand an: laeuft der Abruf, fehlt der Zugang, fehlen die Daten?

        Der Ladezustand steht bewusst vorn. Seit der Abruf beim Start von
        selbst anlaeuft, steht die Karte schon da, waehrend die Buchungen noch
        unterwegs sind - "Keine Eintraege in diesem Zeitraum" behauptet dann
        ein Ergebnis, das noch gar nicht vorliegt, und der Knopf daneben laedt
        ein zweites Mal, was ohnehin schon laeuft.
        """
        if self._loading_month:
            self._empty_title.setText("Buchungen werden geladen")
            self._empty_text.setText("Einen Moment bitte - die Daten kommen gerade aus Jira.")
            self._empty_button.setText("Wird geladen")
            self._empty_button.setEnabled(False)
            return

        self._empty_button.setEnabled(True)
        if self._settings_complete():
            self._empty_title.setText("Keine Einträge in diesem Zeitraum")
            self._empty_text.setText("Hole die Buchungen aus Jira oder wähle einen anderen Monat.")
            self._empty_button.setText("Aus Jira laden")
        else:
            self._empty_title.setText("Noch keine Daten")
            self._empty_text.setText("Hinterlege zuerst Deinen Jira-Zugang in den Einstellungen.")
            self._empty_button.setText("Einstellungen öffnen")

    def _settings_complete(self) -> bool:
        """True, wenn Host, Token und E-Mail gesetzt sind."""
        s = self._settings
        return bool(s.jira_host and s.jira_token and s.email)

    def _maybe_offer_restore(self) -> None:
        """Bietet an, einen verlorenen Zugang aus einer Sicherung zu holen.

        Nur wenn der Zugang tatsaechlich fehlt UND eine Sicherung ihn hat -
        beim echten Erststart (keine Sicherung) passiert nichts. Bewusst mit
        Rueckfrage statt stiller Wiederherstellung.
        """
        if self._settings_complete():
            return
        backup = Settings.latest_access_backup()
        if backup is None:
            return
        label, data = backup
        reply = QMessageBox.question(
            self,
            "Jira-Zugang wiederherstellen",
            f"Der gespeicherte Jira-Zugang fehlt. Aus der Sicherung ({label}) wiederherstellen?",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        for name in ACCESS_FIELDS:
            if name in data:
                setattr(self._settings, name, data[name])
        self._settings.save()
        self._update_empty_state()
        self.show_toast("Jira-Zugang wiederhergestellt")
        self._set_status(f"Zugang wiederhergestellt (Sicherung {label})")

    # --- Abruf ----------------------------------------------------------

    def load_month(self) -> None:
        """Holt die Buchungen des eingestellten Monats aus Jira."""
        if not self._settings_complete():
            self._set_status("Zugang unvollständig - bitte Host, E-Mail und Token hinterlegen.", "error")
            self.open_settings()
            return

        # Vor dem Start, nicht danach: der Faden meldet sich erst mit seinem
        # ersten Fortschritt zurueck, bis dahin stuende sonst weiter die
        # Aussage da, es gebe keine Eintraege.
        self._loading_month = True
        self._update_empty_state()

        first = date(self._year, self._month, 1)
        last = date(self._year, self._month, calendar.monthrange(self._year, self._month)[1])
        self._start_worker(
            first,
            last,
            self._on_loaded,
            f"Lade {_month_name(self._month)} {self._year} ...",
        )

    # --- Ticket-Ansichten -----------------------------------------------

    def _apply_board_settings(self) -> None:
        """Meldet den Ticket-Ansichten, was die Zugangsdaten hergeben.

        Die Ticket-Analyse braucht Host und Token. Fehlen sie, bleibt der
        Menuepunkt sichtbar, aber ausgegraut - so ist das Menue an jeder
        Zeile gleich aufgebaut und der Anwender sieht, dass es die
        Funktion gibt.
        """
        available = bool(self._settings.jira_host and self._settings.jira_token)
        for view in (self._assigned_board, self._relevant_board, self._team_board):
            view.set_report_available(available)
            view.set_anonymized(self._anonymize)
        self._new_tickets.set_report_available(available)
        self._ticket_flow.set_report_available(available)
        self._new_tickets.set_anonymized(self._anonymize, self._display_new_tickets)
        # Nach Ostermontag zaehlt 1T ab Gruendonnerstag, nicht ab dem Montag.
        self._new_tickets.set_workday_check(HolidayService(self._settings.federal_state).is_workday)
        # Die Merkliste gehoert mit hierher: sie kann sich mit jeder
        # Einstellungsaenderung geaendert haben, und ein Auswahlfeld, das
        # nicht nachzieht, laesst eine gepflegte Liste leer aussehen.
        self._apply_team_roster()

    def _current_member(self) -> TeamMember | None:
        """Die im Reiter "Mein Team" gewaehlte Person.

        Returns:
            Das Mitglied, oder None bei leerer Merkliste. Kein Rueckfall auf
            den ersten Eintrag: wer nichts gewaehlt hat, soll keine Liste
            unter einem Namen sehen, den er nicht ausgesucht hat.
        """
        if self._team_board.guest_selected():
            return self._team_guest
        name = self._team_board.current_member()
        if not name:
            return None
        return from_storage(self._settings.team_members).find(name)

    def show_person_tickets(self, account_id: str, name: str) -> None:
        """Zeigt die Tickets einer Person im Reiter "Mein Team".

        Steht die Person auf der Merkliste, wird sie dort gewaehlt - erkannt an
        der Kennung, nicht am Namen: die Merkliste fuehrt Personen bewusst
        unter eigenem Namen. Sonst erscheint sie voruebergehend als Gast, die
        Merkliste bleibt unveraendert.

        Args:
            account_id:
                accountId der Person, wie Jira sie liefert.
            name:
                Anzeigename aus Jira, fuer den Gast.
        """
        try:
            account_id = check_account_id(account_id)
        except AccountIdError:
            self._log.write("Personen-Link ohne brauchbare Kennung ignoriert", Level.WARNING)
            return
        roster = from_storage(self._settings.team_members)
        member = next((m for m in roster.members if account_id in m.account_ids), None)
        if member is not None:
            self._team_board.select_member(member.display_name)
        else:
            self._team_guest = TeamMember(display_name=name.strip() or account_id, account_ids=(account_id,))
            self._team_board.show_guest(self._team_guest.display_name)

        position = _VIEWS.index("Mein Team")
        already_there = self._tabs.currentIndex() == position
        self._board_loaded[MODE_TEAM] = False
        # Der Wechsel laedt von selbst, aber nur mit Zugang und nur beim
        # Hinwechseln. In beiden anderen Faellen hier - ohne Zugang meldet
        # _load_board das in der Statuszeile.
        self._go_to_view(position)
        if already_there or not self._settings_complete():
            self._load_board(MODE_TEAM)

    def add_person_to_team(self, account_id: str, name: str) -> None:
        """Nimmt eine Person aus einem Kontextmenue in die Merkliste auf.

        Args:
            account_id:
                accountId der Person. Eine unbrauchbare Kennung aendert nichts.
            name:
                Anzeigename aus Jira.
        """
        try:
            roster, entry, added = add_person(from_storage(self._settings.team_members), account_id, name)
        except AccountIdError:
            return
        if not added:
            self.show_toast(f"{entry} steht schon auf der Merkliste")
            return
        self._settings.team_members = to_storage(roster)
        self._settings.save()
        self._apply_team_roster()
        # Die neuen Tickets fragen die Merkliste ab - beim naechsten Blick neu holen.
        self._new_loaded = False
        if self._stack.currentIndex() == _NEW_VIEW and self._settings_complete():
            self._load_new_tickets()
        self.show_toast(f"{entry} steht jetzt auf der Merkliste")

    def _add_guest_to_roster(self) -> None:
        """Nimmt den Gast dauerhaft in die Merkliste auf."""
        guest = self._team_guest
        if guest is None:
            return
        roster = from_storage(self._settings.team_members)
        name = guest.display_name
        if not any(set(guest.account_ids) & set(m.account_ids) for m in roster.members):
            # Gleicher Name, andere Kennung: Roster.find sucht ueber den Namen
            # und traefe sonst die falsche Person.
            counter = 2
            while roster.find(name) is not None:
                name = f"{guest.display_name} ({counter})"
                counter += 1
            roster.members.append(guest.with_name(name))
            self._settings.team_members = to_storage(roster)
            self._settings.save()
        self._team_guest = None
        self._team_board.clear_guest()
        self._apply_team_roster()
        self._team_board.select_member(name)
        self.show_toast(f"{name} steht jetzt auf der Merkliste")

    def _on_member_changed(self, _name: str) -> None:
        """Laedt die Ansicht neu, wenn eine andere Person gewaehlt wurde."""
        self._board_loaded[MODE_TEAM] = False
        if self._settings_complete():
            self._load_board(MODE_TEAM)

    def _apply_team_roster(self) -> None:
        """Uebernimmt die Merkliste aus den Einstellungen in den Reiter.

        Muss nach JEDER Aenderung der Einstellungen laufen. Fehlt der Aufruf,
        bleibt das Auswahlfeld leer, obwohl die Merkliste gefuellt ist - genau
        so ist es in der Textual-Fassung passiert.
        """
        roster = from_storage(self._settings.team_members)
        guest = self._team_guest
        if guest is not None and any(set(guest.account_ids) & set(m.account_ids) for m in roster.members):
            # Inzwischen ueber die Einstellungen aufgenommen - dann ist er kein Gast mehr.
            self._team_guest = None
            self._team_board.clear_guest()
        self._team_board.set_members([member.display_name for member in roster.members])
        self._performance.set_members([member.display_name for member in roster.members])
        self._ticket_flow.set_members([member.display_name for member in roster.members])
        self._new_tickets.set_members([member.display_name for member in roster.members])
        # Wer auf der Merkliste steht, bekommt im Kontextmenue kein "hinzufuegen".
        team_ids = frozenset(a for member in roster.members for a in member.account_ids)
        for view in (self._assigned_board, self._relevant_board, self._team_board):
            view.set_team_ids(team_ids)
        self._new_tickets.set_team_ids(team_ids)
        self._ticket_flow.set_team_ids(team_ids)
        self._ticket_flow.set_account_groups([member.account_ids for member in roster.members])

    # --- Neue Tickets ---------------------------------------------------

    @staticmethod
    def _display_new_tickets(tickets: list[BoardTicket]) -> list[BoardTicket]:
        """Die Screenshot-Kopie einer Liste - ueber dieselbe Umformung wie die Ticketlisten."""
        return anonymize_board(Board(groups=[Group(role=Role.UNKNOWN, tickets=tickets)], tickets=tickets)).tickets

    def _on_new_ticket_selected(self) -> None:
        """Neue Auswahl in der Liste. Zaehlt nur, wenn der Reiter vorn steht."""
        self._on_preview_selection(self._new_tickets)

    def _on_new_count(self, count: int) -> None:
        """Traegt die Anzahl in den Reitertitel - dann sieht man sie schon beim Start."""
        self._tabs.setTabText(_NEW_VIEW, "Neue Tickets" if count < 0 else f"Neue Tickets ({count})")

    def _load_new_tickets(self) -> None:
        """Holt die neuen Tickets aller Mitglieder ueber den laengsten Zeitraum.

        Person und Zeitraum filtern danach lokal - ein Wechsel fragt Jira nicht erneut.
        """
        if not self._settings_complete():
            self._new_tickets.show_message("Zugangsdaten fehlen - bitte zuerst die Einstellungen ausfüllen.")
            return
        members = [m for m in from_storage(self._settings.team_members).members if m.account_ids]
        if not members:
            self._new_tickets.show_message(
                "Die Merkliste ist leer. Trage unter Einstellungen > Mein Team ein, "
                "wessen neue Tickets du sehen willst."
            )
            return

        self._new_generation += 1
        generation = self._new_generation
        self._new_loaded = True
        self._new_tickets.show_message("Neue Tickets werden geladen ...")
        self._set_status("Neue Tickets werden geladen ...", "busy")
        worker = NewTicketsWorker(
            self._settings, config_from(self._settings), members, self._new_tickets.since_longest(), self
        )
        worker.log.connect(self._log.write)
        worker.finished_ok.connect(lambda tickets, g=generation: self._on_new_loaded(tickets, g))
        worker.failed.connect(lambda message, g=generation: self._on_new_failed(message, g))
        worker.finished.connect(worker.deleteLater)
        self._running_workers.append(worker)
        worker.start()

    def _on_new_loaded(self, tickets: object, generation: int) -> None:
        """Uebernimmt eine fertige Liste - nur vom juengsten Abruf."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if generation != self._new_generation or not isinstance(tickets, list):
            return
        self._new_tickets.set_tickets(tickets)
        self._set_status(f"Neue Tickets: {len(tickets)} seit {self._new_tickets.since_longest():%d.%m.%Y}")

    def _on_new_failed(self, message: str, generation: int) -> None:
        """Meldet einen gescheiterten Abruf."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if generation != self._new_generation:
            return
        # Beim naechsten Besuch erneut versuchen statt auf dem Fehler stehen zu bleiben.
        self._new_loaded = False
        self._new_tickets.show_message(message)
        self._set_status(message, "error")

    # --- Performance-Booster --------------------------------------------

    def _perf_member(self) -> TeamMember | None:
        """Die im Booster gewaehlte Person, None fuer die eigenen Tickets."""
        name = self._performance.current_member()
        if not name:
            return None
        return from_storage(self._settings.team_members).find(name)

    def _on_perf_period_changed(self, period: str) -> None:
        """Merkt sich den Zeitraum und laedt neu."""
        self._qsettings.setValue("performance/period", period)
        self._load_performance()

    def _on_perf_ticket_selected(self) -> None:
        """Neue Auswahl in der Booster-Tabelle. Zaehlt nur, wenn der Reiter vorn steht."""
        self._on_preview_selection(self._performance)

    def _on_perf_hint_ticket(self, key: str) -> None:
        """Ticketnummer in einem Hinweis: ohne Vorschau geht es direkt nach Jira."""
        if self._settings.show_ticket_preview or self._anonymize or not self._settings.jira_host:
            return
        QDesktopServices.openUrl(QUrl(f"{self._settings.jira_host.rstrip('/')}/browse/{key}"))

    def _display_performance(self, report: PerformanceReport) -> PerformanceReport:
        """Der Bericht, wie er angezeigt wird - im Screenshot-Modus als Kopie."""
        return anonymize_performance(report) if self._anonymize else report

    def _load_performance(self) -> None:
        """Startet den Abruf des Boosters fuer Person und Zeitraum.

        Eigener Zaehler: ein Wechsel der Person oder des Zeitraums entwertet
        einen noch laufenden Abruf, ohne die Ticket-Ansichten zu beruehren.
        """
        if not self._settings_complete():
            self._performance.show_message("Zugangsdaten fehlen - bitte zuerst die Einstellungen ausfüllen.")
            return
        name = self._performance.current_member()
        member = self._perf_member()
        if name and member is None:
            self._performance.show_message(f"{name} steht nicht mehr in der Merkliste von Mein Team.")
            return

        self._perf_generation += 1
        generation = self._perf_generation
        self._perf_loaded = True
        self._performance.show_message("Auswertung wird geladen ...")
        self._set_status("Performance-Booster wird geladen ...", "busy")
        worker = PerformanceWorker(
            self._settings,
            config_from(self._settings),
            member,
            self._performance.current_period(),
            Settings.SETTINGS_DIR / "cache" / "changelog",
            self,
        )
        worker.progress.connect(lambda text, g=generation: self._on_perf_progress(text, g))
        worker.log.connect(self._log.write)
        worker.finished_ok.connect(lambda report, g=generation: self._on_perf_loaded(report, g))
        worker.failed.connect(lambda message, g=generation: self._on_perf_failed(message, g))
        worker.finished.connect(worker.deleteLater)
        self._running_workers.append(worker)
        worker.start()

    def _on_perf_progress(self, text: str, generation: int) -> None:
        """Zwischenmeldung - nur vom juengsten Abruf."""
        if generation == self._perf_generation:
            self._set_status(text, "busy")

    def _on_perf_loaded(self, report: object, generation: int) -> None:
        """Uebernimmt einen fertigen Bericht."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if generation != self._perf_generation or not isinstance(report, PerformanceReport):
            return
        self._real_perf = report
        self._performance.set_report(self._display_performance(report))
        self._set_status(f"Performance-Booster: {report.current.done} erledigte Tickets")

    def _on_perf_failed(self, message: str, generation: int) -> None:
        """Meldet einen gescheiterten Abruf."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if generation != self._perf_generation:
            return
        # Beim naechsten Besuch erneut versuchen statt auf dem Fehler stehen zu bleiben.
        self._perf_loaded = False
        self._performance.show_message(message)
        self._set_status(message, "error")

    # --- Ticketfluss ----------------------------------------------------

    def _flow_member(self) -> TeamMember | None:
        """Die Person in der Mitte: Merkliste, Gast oder None fuer sich selbst."""
        name = self._ticket_flow.current_member()
        if name == GUEST:
            return self._flow_guest
        roster = from_storage(self._settings.team_members)
        return next((member for member in roster.members if member.display_name == name), None)

    def _on_flow_period_changed(self, period: str) -> None:
        """Merkt den Zeitraum. Neu geladen wird nur, wenn er weiter zurueckreicht."""
        self._qsettings.setValue("ticket_flow/period", period)
        loaded = self._real_flow
        since = self._ticket_flow.current_since()
        covered = loaded is not None and (loaded.since is None or (since is not None and since >= loaded.since))
        if not covered:
            self._load_ticket_flow()

    def _on_flow_person_clicked(self, account_id: str, name: str) -> None:
        """Setzt eine Person aus dem Kreis in die Mitte."""
        if self._anonymize:
            # Der Name im Bild ist erfunden - als Gast stuende er sonst in der
            # Auswahl, und ein Klick im Screenshot-Modus soll keine fremde
            # Person abrufen.
            self._set_status("Im Screenshot-Modus lässt sich die Mitte nicht per Klick wechseln.")
            return
        if account_id in self._own_ids:
            self._ticket_flow.select_member("")
            return
        roster = from_storage(self._settings.team_members)
        member = next((m for m in roster.members if account_id in m.account_ids), None)
        if member is not None:
            self._ticket_flow.select_member(member.display_name)
            return
        self._flow_guest = TeamMember(display_name=name, account_ids=(account_id,))
        self._ticket_flow.set_guest(name)

    def _on_flow_ticket_selected(self) -> None:
        """Neue Auswahl in der Ticketliste. Zaehlt nur, wenn der Reiter vorn steht."""
        self._on_preview_selection(self._ticket_flow)

    def _open_flow_ticket(self, key: str) -> None:
        """Ticket aus der Liste am Pfeil in Jira oeffnen - nicht im Screenshot-Modus."""
        if self._anonymize or not self._settings.jira_host:
            return
        QDesktopServices.openUrl(QUrl(f"{self._settings.jira_host.rstrip('/')}/browse/{key}"))

    def _show_flow(self, load: FlowLoad) -> None:
        """Zeigt einen Abruf, im Screenshot-Modus als Kopie mit erfundenen Namen."""
        self._ticket_flow.set_anonymized(self._anonymize)
        if self._anonymize:
            self._ticket_flow.set_flow(anonymize_flow(load))
            return
        member = self._flow_member()
        self._ticket_flow.set_flow(load, member.display_name if member is not None else "")

    def _load_avatars(self, accounts: list[str]) -> None:
        """Holt Profilbilder fuer die Kreise im Hintergrund.

        Die Adressen stammen aus der Suche. Wer dort nicht vorkam, bekommt
        seine im Faden nachgeschlagen. Im Screenshot-Modus nichts - die
        Bilder zeigen echte Menschen.
        """
        if self._anonymize or not self._settings_complete() or not accounts:
            return
        known = self._real_flow.data.avatars if self._real_flow is not None else {}
        wanted = {account: known.get(account, "") for account in accounts}
        worker = AvatarWorker(self._settings, wanted, Settings.SETTINGS_DIR / "cache" / "avatars", self)
        worker.log.connect(self._log.write)
        worker.finished_ok.connect(self._on_avatars_loaded)
        worker.finished.connect(worker.deleteLater)
        self._running_workers.append(worker)
        worker.start()

    def _on_avatars_loaded(self, images: object) -> None:
        """Reicht geladene Profilbilder an die Ansicht."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if isinstance(images, dict) and not self._anonymize:
            self._ticket_flow.set_avatars(images)

    def _load_ticket_flow(self) -> None:
        """Holt den Ticketfluss der gewaehlten Person im Hintergrund."""
        if not self._settings_complete():
            self._ticket_flow.show_message("Zugangsdaten fehlen - bitte zuerst die Einstellungen ausfüllen.")
            return
        name = self._ticket_flow.current_member()
        member = self._flow_member()
        if name and member is None:
            self._ticket_flow.show_message(f"{name} steht nicht mehr in der Merkliste von Mein Team.")
            return

        self._flow_generation += 1
        generation = self._flow_generation
        self._flow_loaded = True
        self._real_flow = None
        self._ticket_flow.show_message("Teamflow wird geladen ...")
        self._set_status("Teamflow wird geladen ...", "busy")
        worker = TicketFlowWorker(
            self._settings,
            member,
            self._ticket_flow.current_since(),
            Settings.SETTINGS_DIR / "cache" / "ticket_flow",
            self,
        )
        worker.progress.connect(lambda text, g=generation: self._on_flow_progress(text, g))
        worker.log.connect(self._log.write)
        worker.finished_ok.connect(lambda result, g=generation: self._on_flow_loaded(result, g))
        worker.failed.connect(lambda message, g=generation: self._on_flow_failed(message, g))
        worker.finished.connect(worker.deleteLater)
        self._running_workers.append(worker)
        worker.start()

    def _on_flow_progress(self, text: str, generation: int) -> None:
        """Zwischenmeldung - nur vom juengsten Abruf."""
        if generation == self._flow_generation:
            self._set_status(text, "busy")

    def _on_flow_loaded(self, result: object, generation: int) -> None:
        """Uebernimmt einen fertigen Abruf."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if generation != self._flow_generation or not isinstance(result, FlowLoad):
            return
        if self._ticket_flow.current_member() == "":
            self._own_ids = result.center
        self._real_flow = result
        self._show_flow(result)
        self._set_status(f"Teamflow: {len(result.data.edges)} Wege geladen")

    def _on_flow_failed(self, message: str, generation: int) -> None:
        """Meldet einen gescheiterten Abruf."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if generation != self._flow_generation:
            return
        self._flow_loaded = False
        self._ticket_flow.show_message(message)
        self._set_status(message, "error")

    def _invalidate_boards(self) -> None:
        """Verwirft die geladenen Ticket-Ansichten nach einer Aenderung.

        Die Statuszuordnung kann sich geaendert haben - dann muss neu
        gruppiert werden, und das geht nur ueber einen frischen Abruf.
        Die gerade sichtbare Ansicht laedt sofort, die andere beim
        naechsten Besuch.
        """
        self._board_loaded = {MODE_ASSIGNED: False, MODE_RELEVANT: False, MODE_TEAM: False}
        # Schwellen und Statuszuordnung gelten auch fuer den Booster.
        self._perf_loaded = False
        # Die Merkliste kann sich geaendert haben.
        self._new_loaded = False
        self._flow_loaded = False
        mode = _BOARD_MODES.get(self._stack.currentIndex())
        if mode is not None and self._settings_complete():
            self._load_board(mode)
        elif self._stack.currentIndex() == _PERF_VIEW and self._settings_complete():
            self._load_performance()
        elif self._stack.currentIndex() == _NEW_VIEW and self._settings_complete():
            self._load_new_tickets()
        elif self._stack.currentIndex() == _FLOW_VIEW and self._settings_complete():
            self._load_ticket_flow()

    def _board_view(self, mode: str) -> TicketBoardView:
        """Liefert die Ansicht zu einem Abrufmodus.

        Args:
            mode:
                MODE_ASSIGNED, MODE_RELEVANT oder MODE_TEAM.

        Returns:
            Die zugehoerige Ansicht.
        """
        if mode == MODE_ASSIGNED:
            return self._assigned_board
        if mode == MODE_TEAM:
            return self._team_board
        return self._relevant_board

    def _load_board(self, mode: str) -> None:
        """Startet den Abruf einer Ticket-Ansicht.

        Jede Ansicht fuehrt eine eigene Abruf-Nummer: beide laden unabhaengig
        voneinander, und das Ergebnis der einen darf das der anderen nicht
        entwerten. Ein ueberholter Faden laeuft zu Ende - ein QThread laesst
        sich nicht abbrechen -, sein Ergebnis wird aber verworfen.

        Args:
            mode:
                MODE_ASSIGNED, MODE_RELEVANT oder MODE_TEAM.
        """
        if not self._settings_complete():
            self._set_status(
                "Zugangsdaten fehlen - bitte zuerst die Einstellungen ausfüllen.", "error"
            )
            return

        member = self._current_member() if mode == MODE_TEAM else None
        if mode == MODE_TEAM and member is None:
            # Ohne Person faellt die Abfrage auf currentUser() zurueck - dann
            # staenden die EIGENEN Tickets unter fremdem Namen in der Ansicht.
            # Ein Hinweis ist besser als eine Liste, die stimmig aussieht.
            self._board_view(mode).show_hint(
                "Noch niemand in der Merkliste.\n"
                "Trage unter Einstellungen > Mein Team ein, wessen Ticketstand "
                "du sehen willst."
            )
            self._set_status("")
            return

        self._board_generation[mode] = self._board_generation.get(mode, 0) + 1
        generation = self._board_generation[mode]

        self._set_status("Tickets werden geladen ...", "busy")
        self._board_view(mode).set_loading()
        worker = TicketBoardWorker(
            self._settings, config_from(self._settings), mode, self, member=member
        )
        worker.progress.connect(
            lambda text, m=mode, g=generation: self._on_board_progress(text, m, g)
        )
        # Die JQL-Ausdruecke gehoeren ins Meldungsfenster: dort lassen sie sich
        # kopieren und nachvollziehen. In der Statuszeile schoben sie alles
        # andere weg.
        worker.log.connect(self._log.write)
        worker.finished_ok.connect(
            lambda board, m=mode, g=generation: self._on_board_loaded(board, m, g)
        )
        worker.failed.connect(
            lambda message, m=mode, g=generation: self._on_board_failed(message, m, g)
        )
        worker.finished.connect(worker.deleteLater)
        self._running_workers.append(worker)
        worker.start()

    def _load_statistics(self) -> None:
        """Holt die Zahlen fuer die Diagramme.

        Eine eigene Abfrage ueber die ganze Historie, im Anschluss an die
        Liste. Sie ist klein und schnell - das Ergebnis steht dauerhaft
        unter der Tabelle und muss zur gezeigten Lage passen.
        """
        if not self._settings_complete():
            return
        self._set_status("Auswertung wird geladen ...", "busy")
        worker = TicketStatsWorker(self._settings, self)
        worker.log.connect(self._log.write)
        worker.finished_ok.connect(self._on_statistics)
        worker.failed.connect(lambda message: self._set_status(message, "error"))
        worker.finished.connect(worker.deleteLater)
        self._running_workers.append(worker)
        worker.start()

    def _on_statistics(self, stats: object) -> None:
        """Uebernimmt die ausgewerteten Zahlen in die Diagramme."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        self._assigned_board.set_statistics(stats)
        self._set_status("Auswertung geladen")

    def _board_is_current(self, mode: str, generation: int) -> bool:
        """Prueft, ob ein Ergebnis noch zur juengsten Anforderung gehoert."""
        return generation == self._board_generation.get(mode, 0)

    def _on_board_progress(self, text: str, mode: str, generation: int) -> None:
        """Zwischenmeldung eines laufenden Abrufs."""
        if not self._board_is_current(mode, generation):
            return
        self._set_status(text, "busy")

    def _on_board_loaded(self, board: object, mode: str, generation: int) -> None:
        """Uebernimmt ein fertiges Ergebnis."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if not self._board_is_current(mode, generation):
            return
        view = self._board_view(mode)
        if isinstance(board, Board):
            self._real_boards[mode] = board
            view.set_board(self._display_board(board))
            self._board_loaded[mode] = True
            self._refresh_summary_bar()
            self._set_status(f"{board.count} Tickets geladen")
            if mode == MODE_ASSIGNED:
                # Die Auswertung steht dauerhaft unter der Liste - sie muss
                # zur gerade geladenen Lage passen.
                self._load_statistics()
            if board.unknown_status:
                # Nicht zugeordnete Status duerfen nicht still in einem
                # Sammeltopf verschwinden - sonst merkt niemand, dass die
                # Konfiguration nachzuziehen ist.
                self._log.write(
                    "Status ohne Zuordnung: " + ", ".join(board.unknown_status),
                    Level.WARNING,
                )

    def _on_board_failed(self, message: str, mode: str, generation: int) -> None:
        """Meldet einen gescheiterten Abruf in der Ansicht und im Protokoll."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if not self._board_is_current(mode, generation):
            return
        self._set_status(message, "error")
        self._board_view(mode).set_failed(message)
        self._log.write(message, Level.ERROR)

    def _start_worker(
        self,
        first: date,
        last: date,
        on_ok: Callable[[Timesheet, int], None],
        status: str,
        channel: str = _CHANNEL_MONTH,
    ) -> None:
        """Startet einen Abruf und entwertet einen eventuell laufenden.

        Frueher kehrte der Lader bei laufendem Faden wortlos zurueck: Ein
        Zeitraumwechsel mitten im Abruf wurde stillschweigend verschluckt, und
        das spaeter eintreffende Ergebnis landete in einer Ansicht, die
        laengst einen anderen Monat zeigte. Ein QThread laesst sich nicht
        abbrechen, deshalb laeuft der ueberholte Faden zu Ende - sein Ergebnis
        wird aber anhand der Abruf-Nummer verworfen.

        Args:
            first:
                Erster Tag des Zeitraums.
            last:
                Letzter Tag des Zeitraums.
            on_ok:
                Nimmt das fertige Ergebnis samt Abruf-Nummer entgegen.
            status:
                Text fuer die Statuszeile, solange der Abruf laeuft.
            channel:
                Welcher Zaehler gilt - Monat oder Jahr. Getrennt, weil beide
                gleichzeitig laufen duerfen.
        """
        generation = self._next_generation(channel)

        self._set_status(status, "busy")
        worker = WorklogWorker(self._settings, first, last, self)
        worker.progress.connect(
            lambda text, g=generation, c=channel: self._on_progress(text, g, c)
        )
        # Ausfuehrliches (die JQL-Ausdruecke) nur ins Meldungsfenster.
        worker.log.connect(self._log.write)
        worker.finished_ok.connect(lambda ts, g=generation: on_ok(ts, g))
        worker.failed.connect(
            lambda msg, g=generation, c=channel: self._on_failed(msg, g, c)
        )
        worker.finished.connect(
            lambda g=generation, c=channel: self._on_worker_done(g, c)
        )
        # Ueberholte Faeden geben sich nach ihrem Ende selbst frei, sonst
        # sammeln sie sich als Kinder des Fensters an.
        worker.finished.connect(worker.deleteLater)
        self._running_workers.append(worker)
        self._worker = worker
        worker.start()

    def _next_generation(self, channel: str) -> int:
        """Zaehlt den Zaehler des Kanals hoch und liefert die neue Nummer."""
        if channel == _CHANNEL_YEAR:
            self._year_generation += 1
            return self._year_generation
        self._load_generation += 1
        return self._load_generation

    def _is_current(self, generation: int | None, channel: str = _CHANNEL_MONTH) -> bool:
        """Gehoert eine Rueckmeldung noch zum juengsten Abruf ihres Kanals?"""
        if generation is None:
            return True
        aktuell = self._year_generation if channel == _CHANNEL_YEAR else self._load_generation
        return generation == aktuell

    def _on_progress(
        self, text: str, generation: int | None = None, channel: str = _CHANNEL_MONTH
    ) -> None:
        """Fortschritt eines Abrufs - der eines ueberholten wird verworfen."""
        if not self._is_current(generation, channel):
            return
        self._set_status(text, "busy")

    def _on_loaded(self, timesheet: Timesheet, generation: int | None = None) -> None:
        if not self._is_current(generation):
            return
        # Vor set_timesheet: das ruft _update_empty_state und soll dort den
        # fertigen Stand sehen, nicht mehr den Ladehinweis.
        self._loading_month = False
        self.set_timesheet(timesheet)
        # Rechts in der Statusleiste steht der Verbindungszustand, nicht die
        # Summe - die Stunden zeigt schon die Kennzahlen-Leiste in der Mitte.
        self._set_status(f"Verbunden mit {self._host_label()}")

    def _on_failed(
        self, message: str, generation: int | None = None, channel: str = _CHANNEL_MONTH
    ) -> None:
        if not self._is_current(generation, channel):
            return
        if channel == _CHANNEL_YEAR:
            # Die Stundenliste hat mit dem Jahresabruf nichts zu tun - sie aus
            # fremdem Anlass zu leeren waere ein Datenverlust.
            self._set_status(message, "error")
            return
        self._loading_month = False
        self.set_timesheet(None)
        self._set_status(message, "error")

    def _display_host(self) -> str:
        """Der anzuzeigende Jira-Host - im Screenshot-Modus der Dummy-Host."""
        if self._anonymize:
            return FAKE_HOST
        return self._settings.jira_host

    def _host_label(self) -> str:
        """Der Jira-Host ohne Schema und Schraegstrich, fuer die Statusmeldung."""
        host = self._display_host().strip()
        for prefix in ("https://", "http://"):
            if host.startswith(prefix):
                host = host[len(prefix) :]
        return host.rstrip("/") or "Jira"

    # --- Anonymisierung (Screenshot-Modus) ------------------------------

    def _display_ts(self, timesheet: Timesheet | None) -> Timesheet | None:
        """Liefert im Screenshot-Modus die Dummy-Kopie, sonst die Rohdaten."""
        if timesheet is None or not self._anonymize:
            return timesheet
        return anonymize_timesheet(timesheet)

    def _display_board(self, board: Board | None) -> Board | None:
        """Liefert im Screenshot-Modus die Dummy-Kopie, sonst die Rohdaten."""
        if board is None or not self._anonymize:
            return board
        return anonymize_board(board)

    def _toggle_anonymize(self) -> None:
        """Schaltet den Screenshot-Modus (Dummy-Daten) an oder aus.

        Tickets, Ticket-Texte, Autoren und der Jira-Host werden in allen
        Ansichten und im Meldungsfenster durch Dummy-Werte ersetzt. Die echten
        Daten bleiben erhalten und kehren beim erneuten Umschalten zurueck.
        """
        self._anonymize = not self._anonymize
        self._anon_badge.setVisible(self._anonymize)
        # Meldungsfenster zensieren bzw. wieder Klartext zeigen.
        self._log.set_censor(
            log_censor_map(self._settings.email, self._settings.jira_host) if self._anonymize else {}
        )
        # Ansichten aus den echten Rohdaten neu aufbauen - jetzt (ent)anonymisiert.
        if self._real_ts is not None:
            self.set_timesheet(self._real_ts)
        if self._year_ts is not None and self._year_loaded_for == self._year:
            self._aggregate_year(self._display_ts(self._year_ts))
        # Die Ticket-Ansichten ebenfalls aus den echten Rohdaten neu aufbauen.
        for mode, real in self._real_boards.items():
            view = self._board_view(mode)
            view.set_anonymized(self._anonymize)
            if real is not None:
                view.set_board(self._display_board(real))
        if self._real_perf is not None:
            self._performance.set_report(self._display_performance(self._real_perf))
        if self._real_flow is not None:
            self._show_flow(self._real_flow)
        self._new_tickets.set_anonymized(self._anonymize, self._display_new_tickets)
        self._refresh_summary_bar()
        self._update_preview()
        # Verbindungszustand mit dem nun ggf. verschleierten Host neu schreiben.
        if self._real_ts is not None or self._year_ts is not None:
            self._set_status(f"Verbunden mit {self._host_label()}")
        self.show_toast(t("notify.anonymized" if self._anonymize else "notify.deanonymized"))
        self._commands.refresh("view.anonymize")

    def _on_worker_done(
        self, generation: int | None = None, channel: str = _CHANNEL_MONTH
    ) -> None:
        """Ein Faden ist fertig - der juengste gibt den Platz frei."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]
        if not self._is_current(generation, channel):
            return  # ein ueberholter Faden - der aktuelle laeuft weiter
        self._worker = None
        if channel == _CHANNEL_YEAR:
            # Der Ladehinweis der Stundenliste gehoert dem Monatsabruf.
            return
        # Netz gegen einen Faden, der weder Ergebnis noch Fehler gemeldet hat:
        # sonst bliebe die Karte fuer immer auf "wird geladen" stehen.
        if self._loading_month:
            self._loading_month = False
            self._update_empty_state()

    def load_year(self) -> None:
        """Holt alle zwoelf Monate des Jahres in einem einzigen Bereichs-Abruf."""
        if not self._settings_complete():
            self._set_status("Zugang unvollständig - bitte Host, E-Mail und Token hinterlegen.", "error")
            self.open_settings()
            return
        self._start_worker(
            date(self._year, 1, 1),
            date(self._year, 12, 31),
            self._on_year_loaded,
            f"Lade Jahr {self._year} ...",
            channel=_CHANNEL_YEAR,
        )

    def _on_year_loaded(self, timesheet: Timesheet, generation: int | None = None) -> None:
        """Aggregiert einen Jahres-Stundenzettel in die zwoelf Monatskacheln."""
        if not self._is_current(generation, _CHANNEL_YEAR):
            return
        self._booking_resolver().assign(timesheet.days)
        self._year_ts = timesheet
        self._aggregate_year(self._display_ts(timesheet))
        self._set_status(f"Verbunden mit {self._host_label()}")

    def _aggregate_year(self, timesheet: Timesheet | None) -> None:
        """Fuellt die Jahreskacheln aus einem (ggf. anonymisierten) Jahres-Zettel."""
        if timesheet is None:
            return
        hours: dict[int, float] = {}
        entries: dict[int, int] = {}
        manual: dict[int, float] = {}
        days: dict[int, set[date]] = {}
        # Soll, Kontingent und Top-Tickets sehen nur normale Arbeit, die
        # Buchungsarten (Rufbereitschaft usw.) stehen getrennt daneben.
        work = [entry for entry in timesheet.all_entries if not entry.category]
        for entry in work:
            month = entry.date.month
            hours[month] = hours.get(month, 0.0) + entry.hours
            entries[month] = entries.get(month, 0) + 1
            if entry.manual:
                manual[month] = manual.get(month, 0.0) + entry.hours
            days.setdefault(month, set()).add(entry.date)
        booked = {month: len(dates) for month, dates in days.items()}
        by_month: dict[int, list[WorklogEntry]] = {}
        for entry in work:
            by_month.setdefault(entry.date.month, []).append(entry)
        top = {month: _top_tickets(es) for month, es in by_month.items()}
        self._year_booking = self._booking_by_month(timesheet.all_entries)
        self._year_hours = hours
        self._year_entries = entries
        self._year_booked = booked
        self._year_manual = manual
        self._year_top = top
        self._year_loaded_for = self._year
        self._year_view.set_year(
            self._year, hours, entries, self._settings.hours_per_day, self._settings.federal_state,
            booked_days_by_month=booked, manual_by_month=manual, top_tickets_by_month=top,
            booking_by_month=self._year_booking,
        )
        self._apply_forecast()

    def start_initial_load(self) -> None:
        """Laedt beim Start, sobald der Zugang vollstaendig ist.

        Wer den Zugang hinterlegt hat, will die Zahlen sehen und nicht erst
        einen Knopf suchen. Ohne vollstaendigen Zugang bleibt es beim
        Leerzustand - ein Abruf ohne Token endet in einer Fehlermeldung, und
        die als Begruessung ist schlechter als ein leeres Fenster mit einem
        Hinweis, was zu tun ist.

        Bewusst erst NACH show(): das Fenster soll sofort stehen, der Abruf
        laeuft danach im Hintergrund an.
        """
        if self._settings_complete():
            self.load_month()

    def reload_current(self) -> None:
        """Laedt die sichtbare Ansicht neu UND immer den Stundenzettel.

        Der Stundenzettel ist der Zweck der Anwendung - er darf nie alt sein,
        nur weil gerade eine Ticketliste im Vordergrund stand. Frueher lud F5
        ausschliesslich die aktive Ansicht: wer in "Meine Tickets"
        aktualisiert hatte und danach auf den Stundenzettel wechselte, sah
        dort den alten Stand und musste ein zweites Mal F5 druecken.

        Die uebrigen Ansichten werden nur als veraltet vermerkt und laden beim
        naechsten Hinwechseln von selbst nach (_on_view_changed). Sie sofort
        mitzuziehen waere teuer und meist umsonst - ein Abruf kostet Minuten,
        und "Mein Team" fragt dabei eine fremde Person ab.

        Die Jahresansicht bleibt aussen vor, solange sie nicht selbst im
        Vordergrund steht: zwoelf Monate sind der teuerste Abruf ueberhaupt.
        Auch sie laedt beim naechsten Hinwechseln neu.
        """
        position = self._stack.currentIndex()
        mode = _BOARD_MODES.get(position)

        if not self._settings_complete():
            # Ohne Zugang bleibt es beim bisherigen Verhalten der sichtbaren
            # Ansicht - ein Sammel-Abruf wuerde nur denselben Hinweis dreimal
            # zeigen, und load_month oeffnet dabei die Einstellungen.
            if mode is not None:
                self._load_board(mode)
            elif position == _PERF_VIEW:
                self._load_performance()
            elif position == _NEW_VIEW:
                self._load_new_tickets()
            elif position == _FLOW_VIEW:
                self._load_ticket_flow()
            elif position == _YEAR_VIEW:
                self.load_year()
            else:
                self.load_month()
            return

        # Alles, was jetzt nicht abgerufen wird, gilt als veraltet.
        for anderer in self._board_loaded:
            if anderer != mode:
                self._board_loaded[anderer] = False
        if position != _YEAR_VIEW:
            self._year_loaded_for = None
        if position != _PERF_VIEW:
            self._perf_loaded = False
        if position != _NEW_VIEW:
            self._new_loaded = False
        if position != _FLOW_VIEW:
            self._flow_loaded = False

        if mode is not None:
            self._load_board(mode)
        elif position == _PERF_VIEW:
            self._load_performance()
        elif position == _NEW_VIEW:
            self._load_new_tickets()
        elif position == _FLOW_VIEW:
            self._load_ticket_flow()
        elif position == _YEAR_VIEW:
            self._year_loaded_for = None
            self.load_year()

        # Der Stundenzettel immer. Steht er selbst im Vordergrund, ist das der
        # einzige Abruf; sonst laeuft er daneben, auf eigenem Zaehler.
        self.load_month()

    def _set_status(self, text: str, state: str = "") -> None:
        """Schreibt in Statuszeile und Meldungsfenster.

        Die Statuszeile zeigt nur den letzten Stand, das Meldungsfenster den
        ganzen Verlauf - bei einem fehlgeschlagenen Abruf braucht man beides.

        Der Zustand "busy" blendet zugleich den Fortschrittsbalken ein. Das
        haengt bewusst hier und nicht an den einzelnen Ladepfaden: so bekommt
        JEDER Abruf - Monat, Jahr und die Ticket-Ansichten - dieselbe Anzeige,
        auch ein spaeter hinzukommender.

        Args:
            text:
                Der anzuzeigende Stand.
            state:
                "busy", "error" oder leer.
        """
        self._log.write(text, _LEVELS.get(state, Level.INFO))
        self._busy.setVisible(state == "busy")
        self._status.setText(text)
        self._status.setProperty("state", state)
        style = self._status.style()
        style.unpolish(self._status)
        style.polish(self._status)

    def log_message(self, text: str) -> None:
        """Schreibt eine Meldung ins Meldungsfenster, ohne die Statuszeile.

        Fuer ausfuehrliche Ausgaben aus Dialogen - etwa die JQL-Ausdruecke
        der Ticket-Analyse. Sie gehoeren in den Verlauf, aber nicht in
        eine einzeilige Anzeige.

        Args:
            text:
                Die Meldung.
        """
        self._log.write(text)

    def show_toast(self, text: str) -> None:
        """Zeigt eine kurze, selbst verschwindende Benachrichtigung unten rechts."""
        icon = qta.icon("mdi6.check-circle", color=palette_for(self._mode).green).pixmap(24, 24)
        self._toast.show_message(text, icon)

    # --- Ereignisse -----------------------------------------------------

    def _on_empty_button(self) -> None:
        """Der Knopf im Leerzustand tut, was gerade ansteht."""
        if self._settings_complete():
            self.load_month()
        else:
            self.open_settings()

    def open_settings(self) -> None:
        """Oeffnet die Einstellungen und uebernimmt das Ergebnis."""
        dialog = SettingsDialog(self._settings, self)
        if dialog.exec() != int(SettingsDialog.DialogCode.Accepted):
            return
        booking_before = self._booking_fingerprint()
        self._settings = dialog.result_settings()
        self._settings.save()
        if self._booking_fingerprint() != booking_before:
            self._apply_booking_categories()
        self._apply_column_settings()
        self._apply_manual_color()
        self._apply_day_total_colors()
        self._apply_board_settings()
        self._apply_preview_setting()
        self._busy.set_style(self._settings.busy_indicator)
        # Der Modell-Reset beim Anwenden klappt den Baum zu - gemerkten Zustand
        # wiederherstellen, sonst steht die gruppierte Liste voellig eingeklappt.
        self._apply_group_state()
        self._update_empty_state()
        self._set_status("Einstellungen gespeichert")
        self.show_toast("Einstellungen gespeichert")
        # Akzentfarbe und (bei fester Wahl) Erscheinungsbild uebernehmen und die
        # Oberflaeche neu einfaerben - der app-weite Palette-/QSS-Neuaufbau laeuft
        # ueber theme_changed im Einstiegspunkt.
        set_accent(self._settings.accent)
        set_scale(self._settings.ui_scale)
        set_effects(effects_of(self._settings))
        apply_color_scheme_settings(self._settings.color_scheme, self._settings.use_color_scheme)
        if self._settings.theme in ("dark", "light"):
            self._mode = Mode(self._settings.theme)
        self._reapply_theme()
        # Der Schalter kann sich gerade geaendert haben - die Auswahl in der
        # Werkzeugleiste haengt an ihm.
        self._refresh_theme_combo()

    # --- Export ---------------------------------------------------------

    def export_file(self) -> None:
        """Schreibt den aktuellen Stundenzettel.

        Das Format waehlt der Anwender im Speichern-Dialog - Excel, PDF, JSON
        oder Markdown. Frueher lag jedes Format auf einem eigenen Menuepunkt,
        obwohl alle denselben Dialog oeffneten.
        """
        if self._timesheet is None:
            self._set_status("Erst Daten laden, dann exportieren.", "error")
            return
        service = ExportService(self._settings)
        try:
            result = service.export(self._timesheet, self)
        except Exception as exc:  # noqa: BLE001 - der Grund gehoert in die Anzeige
            self._set_status(f"Export fehlgeschlagen: {exc}", "error")
            return
        if result.cancelled:
            return
        self._set_status(f"Gespeichert: {result.path}")
        service.open_file(result.path)

    def print_preview(self) -> None:
        """Zeigt die Druckvorschau."""
        if self._timesheet is None:
            self._set_status("Erst Daten laden, dann drucken.", "error")
            return
        ExportService(self._settings).show_print_preview(self._timesheet, self)

    def toggle_log(self) -> None:
        """Blendet das Meldungsfenster ein oder aus und merkt sich das."""
        visible = not self._log.isVisible()
        self._log.setVisible(visible)
        self._settings.log_visible = visible
        self._settings.save()

    def open_ticket_report(self, ticket: str = "") -> None:
        """Oeffnet die Ticket-Analyse.

        Der Dialog holt die Ticketdaten selbst und schreibt den Bericht als
        HTML-Datei - der Stundenzettel bleibt davon unberuehrt.

        Args:
            ticket:
                Vorbelegung des Eingabefelds. Aus dem Kontextmenue kommt hier
                das Ticket der angeklickten Zeile.
        """
        from jira_timesheet_qt.ui.ticket_analysis_dialog import TicketAnalysisDialog

        TicketAnalysisDialog(self._settings, self, ticket=ticket).exec()

    def open_about(self) -> None:
        """Zeigt den Info-Dialog."""
        AboutDialog(self).exec()

    def _shift_month(self, delta: int) -> None:
        """Blaettert um einen Monat vor oder zurueck."""
        month = self._month + delta
        year = self._year
        if month < 1:
            month, year = 12, year - 1
        elif month > 12:
            month, year = 1, year + 1
        self._month, self._year = month, year
        self._update_period_labels()
        # None statt des alten Stundenzettels: der gehoert zum vorigen Monat.
        # Mit ihm galt bis zum Eintreffen der Daten jeder vergangene Tag als
        # fehlend, und die Ansicht blitzte rot auf.
        self._calendar.set_month(
            self._year, self._month, None, self._settings.federal_state, self._settings.hours_per_day
        )
        if self._settings_complete():
            self.load_month()

    def _on_view_changed(self, position: int) -> None:
        self._stack.setCurrentIndex(position)
        self._refresh_summary_bar()
        # Beim ersten Wechsel in die Jahresansicht (oder nach Jahreswechsel) alle
        # zwoelf Monate in einem Bereichs-Abruf laden.
        if (
            position == _YEAR_VIEW
            and self._settings_complete()
            and self._year_loaded_for != self._year
        ):
            self.load_year()
        # Ticket-Reiter: beim ersten Besuch laden, danach nur auf Zuruf.
        mode = _BOARD_MODES.get(position)
        if mode is not None and not self._board_loaded[mode] and self._settings_complete():
            self._load_board(mode)
        if position == _PERF_VIEW and not self._perf_loaded and self._settings_complete():
            self._load_performance()
        if position == _NEW_VIEW and not self._new_loaded and self._settings_complete():
            self._load_new_tickets()
        if position == _FLOW_VIEW and not self._flow_loaded and self._settings_complete():
            self._load_ticket_flow()

    def _update_year_view(self, timesheet: Timesheet | None) -> None:
        """Traegt die Summen des geladenen Zeitraums in die Jahresansicht.

        Geladen ist immer nur ein Monat - die uebrigen Kacheln bleiben leer,
        bis der Anwender sie besucht hat.
        """
        if timesheet is not None and timesheet.all_entries:
            work = [e for e in timesheet.all_entries if not e.category]
            self._year_hours[self._month] = timesheet.work_hours
            self._year_entries[self._month] = len(work)
            self._year_booked[self._month] = len({e.date for e in work})
            self._year_manual[self._month] = sum(e.hours for e in work if e.manual)
            self._year_top[self._month] = _top_tickets(work)
            self._year_booking.update(self._booking_by_month(timesheet.all_entries))
        self._year_view.set_year(
            self._year,
            self._year_hours,
            self._year_entries,
            self._settings.hours_per_day,
            self._settings.federal_state,
            booked_days_by_month=self._year_booked,
            manual_by_month=self._year_manual,
            top_tickets_by_month=self._year_top,
            booking_by_month=self._year_booking,
        )

    def _on_day_selected(self, cell: DayCell) -> None:
        """Klick auf eine Kachel meldet den Tag; Doppelklick zeigt die Details."""
        if cell.entries:
            self._current_entry = cell.entries[0]
            self._set_status(f"{cell.day:%d.%m.%Y}: {len(cell.entries)} Einträge")
        else:
            self._current_entry = None
            reason = cell.holiday or ("Wochenende" if cell.is_weekend else "keine Buchung")
            self._set_status(f"{cell.day:%d.%m.%Y}: {reason}")

    def _on_day_activated(self, cell: DayCell) -> None:
        """Doppelklick auf eine Kachel oeffnet die Details des ersten Eintrags."""
        if cell.entries:
            self._show_detail(cell.entries[0])

    def _on_month_selected(self, month: int) -> None:
        """Klick auf eine Monatskachel wechselt dorthin und laedt."""
        self._month = month
        self._update_period_labels()
        self._tabs.setCurrentIndex(0)
        self._stack.setCurrentIndex(0)
        if self._settings_complete():
            self.load_month()

    def _on_row_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        """Merkt sich den gewaehlten Eintrag fuer den Details-Befehl und die Vorschau."""
        self._current_entry = current.data(ENTRY_ROLE) if current.isValid() else None
        self._on_preview_selection(self._list_splitter)

    def _on_board_ticket_selected(self, view: TicketBoardView) -> None:
        """Neue Auswahl in einer Ticketliste. Zaehlt nur, wenn diese Liste vorn steht."""
        self._on_preview_selection(view)

    def _on_preview_selection(self, page: QWidget) -> None:
        """Neue Auswahl auf einer Seite: Vorschau herein- oder hinausgleiten lassen.

        Steht noch keine Vorschau, laedt das Ticket sofort statt nach der
        Wartezeit - sonst glitte der alte Stand herein. Danach entprellt der
        Zeitgeber wie gehabt das Blaettern mit den Pfeiltasten.

        Args:
            page:
                Die Seite, deren Auswahl sich geaendert hat. Nur die vordere zaehlt.
        """
        if not self._settings.show_ticket_preview or self._stack.currentWidget() is not page:
            return
        if self._preview.isHidden() and self._preview_wanted():
            self._preview_timer.stop()
            self._update_preview()
        else:
            self._preview_timer.start()
        self._sync_preview_visibility(animate=True)

    def _close_preview(self) -> None:
        """Schliessen per x oder Esc: hebt die Auswahl der Seite auf.

        Ohne Auswahl gleitet die Vorschau hinaus. Weil die Auswahl weg ist,
        bringt auch ein erneuter Klick auf dasselbe Ticket sie zurueck.
        """
        page = self._stack.currentWidget()
        if page is self._list_splitter:
            for view in (self._table, self._tree):
                view.clearSelection()
                view.setCurrentIndex(QModelIndex())
            # Ohne gueltige Zeile meldet das Modell keinen Wechsel - der Eintrag geht trotzdem.
            self._current_entry = None
        elif isinstance(page, (TicketBoardView, NewTicketsView, PerformanceView, TicketFlowView)):
            page.clear_selection()
        self._sync_preview_visibility(animate=True)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        """Esc in einer Liste schliesst die Vorschau.

        Die Listen reichen Esc ungenutzt nach oben durch. Ein offener Zelleditor
        faengt es vorher ab, dort bricht Esc weiter nur die Bearbeitung ab.
        """
        focus = QApplication.focusWidget()
        if (
            event.key() == Qt.Key.Key_Escape
            and not self._preview.isHidden()
            and focus is not None
            and self._stack.isAncestorOf(focus)
        ):
            self._close_preview()
            event.accept()
            return
        super().keyPressEvent(event)

    def _preview_host(self, page: int) -> QSplitter | None:
        """Der Trenner, der auf einer Seite die Vorschau aufnimmt - None fuer Monat und Jahr."""
        if self._stack.widget(page) is self._list_splitter:
            return self._list_splitter
        if page == _PERF_VIEW:
            return self._performance.preview_host()
        if page == _NEW_VIEW:
            return self._new_tickets.preview_host()
        if page == _FLOW_VIEW:
            return self._ticket_flow.preview_host()
        mode = _BOARD_MODES.get(page)
        return self._board_view(mode).preview_host() if mode is not None else None

    def _on_page_changed(self, page: int) -> None:
        """Nimmt die Vorschau auf die neue Seite mit und zeigt dort deren Auswahl."""
        host = self._preview_host(page)
        if host is None:
            return
        self._move_preview_to(host)
        # Eine noch wartende Auswahl der alten Seite ist ueberholt.
        self._preview_timer.stop()
        self._update_preview()

    def _move_preview_to(self, host: QSplitter) -> None:
        """Haengt die Vorschau rechts in einen anderen Trenner und nimmt die Breiten mit."""
        # Mitten in einer Fahrt haengt sie ueber der Liste, nicht im Trenner.
        self._finish_preview_animation()
        if host.indexOf(self._preview) >= 0:
            return
        old = self._preview.parentWidget()
        sizes = old.sizes() if isinstance(old, QSplitter) and old.count() == 2 else []
        host.addWidget(self._preview)
        self._watch_preview_width(host)
        host.setStretchFactor(0, 3)
        host.setStretchFactor(1, 2)
        # Eine ausgeblendete Vorschau hat die Breite 0 - die taugt nicht als Vorlage.
        if len(sizes) == 2 and min(sizes) > 0:
            host.setSizes(sizes)
        # Ohne Fahrt: ein Reiterwechsel zeigt sofort den Stand der neuen Seite.
        self._sync_preview_visibility()
        # Kein setVisible noetig: der Trenner uebernimmt die zuletzt gesetzte
        # Sichtbarkeit (per Mutationsprobe am 15.09.2026 belegt, beide Faelle
        # sind getestet).

    # --- Ticket-Vorschau ------------------------------------------------

    def _preview_cache(self) -> IssuePreviewCache:
        """Der Cache des aktuellen Hosts.

        Zur Laufzeit aufgeloest statt beim Import: Tests verlegen
        Settings.SETTINGS_DIR, und ein Host-Wechsel in den Einstellungen
        greift ohne Neustart.
        """
        return IssuePreviewCache(Settings.SETTINGS_DIR / "cache" / "issues", self._settings.jira_host)

    def _apply_preview_setting(self) -> None:
        """Blendet die Vorschau ein oder aus. Beim Einschalten gehen alte Cache-Eintraege."""
        on = self._settings.show_ticket_preview
        self._sync_preview_visibility()
        self._preview.set_host(self._settings.jira_host)
        # Unter dem Cache des Hosts liegen die Bilder je Ticket.
        self._preview.set_image_root(self._preview_cache().directory)
        if not on:
            self._preview_timer.stop()
            return
        self._preview_cache().prune(datetime.now())
        self._update_preview()

    def _preview_wanted(self) -> bool:
        """Ob die Vorschau stehen soll: eingeschaltet und ein Ticket gewaehlt.

        Ohne Auswahl stand sie als leeres Drittel mit "Kein Ticket gewaehlt"
        neben jeder Liste (Michael, 27.10.2026). Neben dem leeren Stundenzettel
        fehlt sie seit dem 23.09.2026 aus demselben Grund.
        """
        if not self._settings.show_ticket_preview:
            return False
        if self._preview.parentWidget() is self._list_splitter and self._list_stack.currentIndex() == 0:
            return False
        return self._preview_key(self._stack.currentIndex())[0] is not None

    def _sync_preview_visibility(self, *_args: object, animate: bool = False) -> None:
        """Die einzige Stelle, die die Vorschau ein- oder ausblendet.

        Args:
            animate:
                True gleitet sie herein oder hinaus - nur fuer eine neue Auswahl,
                nicht fuer Reiterwechsel und Einstellungen.
        """
        wanted = self._preview_wanted()
        shown = self._preview_anim_show if self._preview_anim is not None else not self._preview.isHidden()
        if wanted == shown:
            return
        if animate:
            self._slide_preview(wanted)
            return
        self._finish_preview_animation()
        self._preview.setVisible(wanted)
        if wanted:
            self._apply_preview_width()

    @staticmethod
    def _list_min_width(host: QSplitter) -> int:
        """Mindestbreite der Liste links im Trenner, mindestens PREVIEW_LIST_MIN."""
        page = host.widget(0)
        if page is None:
            return PREVIEW_LIST_MIN
        return max(PREVIEW_LIST_MIN, page.minimumWidth(), page.minimumSizeHint().width())

    def _preview_target(self, host: QSplitter) -> int:
        """Breite der Vorschau: zuletzt gezogen, sonst zwei Fuenftel, mit Platz fuer die Liste."""
        total = host.width()
        width = self._preview_width or round(total * 0.4)
        room = total - host.handleWidth() - self._list_min_width(host)
        return max(self._preview_min_width, min(width, room))

    def _apply_preview_width(self) -> None:
        """Setzt die Breite der Vorschau im Trenner: gemerkt oder zwei Fuenftel."""
        host = self._preview.parentWidget()
        if isinstance(host, QSplitter) and host.count() == 2 and host.width() > 0:
            total = host.width()
            target = self._preview_target(host)
            host.setSizes([total - target, target])

    def _slide_preview(self, show: bool) -> None:
        """Laesst die Vorschau von rechts herein- oder nach rechts hinausgleiten.

        Sie gleitet ueber der Liste, nicht im Trenner. Im Trenner verteilte die
        Liste ihre Spalten in jedem Bild neu: 58 ms je Bild neben 1200 Tickets,
        ohne Liste 10 ms (gemessen offscreen am 27.10.2026). So passt die Liste
        ihre Breite nur einmal an - beim Hereingleiten am Ende, beim
        Hinausgleiten am Anfang. Steht der Trenner nicht auf dem Bildschirm
        (Tests, verdecktes Fenster), gilt der Endzustand sofort.
        """
        self._finish_preview_animation()
        host = self._preview.parentWidget()
        stage = host.parentWidget() if isinstance(host, QSplitter) else None
        if (
            not isinstance(host, QSplitter)
            or stage is None
            or host.count() != 2
            or not host.isVisible()
            or self._preview_anim_ms <= 0
        ):
            self._preview.setVisible(show)
            if show:
                self._apply_preview_width()
            return
        area = host.geometry()
        width = self._preview_target(host) if show else self._preview.width()
        right = area.x() + area.width()
        # Raus aus dem Trenner, als Ebene ueber der Liste. Im Trenner selbst
        # ginge das nicht - er nimmt jedes neue Kind als weiteren Bereich auf.
        self._preview.setParent(stage)
        # Als Ebene braucht sie eine eigene Flaeche, sonst scheint die Liste durch.
        self._preview.setAutoFillBackground(True)
        self._preview.setGeometry(right if show else right - width, area.y(), width, area.height())
        self._preview.show()
        self._preview.raise_()
        anim = QVariantAnimation(self)
        anim.setStartValue(right if show else right - width)
        anim.setEndValue(right - width if show else right)
        anim.setDuration(self._preview_anim_ms)
        anim.setEasingCurve(QEasingCurve.Type.OutCubic if show else QEasingCurve.Type.InCubic)
        anim.valueChanged.connect(lambda x: self._preview.move(int(x), area.y()))
        anim.finished.connect(self._finish_preview_animation)
        self._preview_anim = anim
        self._preview_anim_host = host
        self._preview_anim_show = show
        anim.start()

    def _finish_preview_animation(self) -> None:
        """Beendet eine laufende Fahrt und legt die Vorschau zurueck rechts in den Trenner."""
        anim = self._preview_anim
        if anim is None:
            return
        self._preview_anim = None
        anim.stop()
        anim.deleteLater()
        host = self._preview_anim_host
        self._preview_anim_host = None
        self._preview.setAutoFillBackground(False)
        if host is not None:
            host.addWidget(self._preview)
            host.setStretchFactor(0, 3)
            host.setStretchFactor(1, 2)
        self._preview.setVisible(self._preview_anim_show)
        if self._preview_anim_show:
            self._apply_preview_width()

    def _watch_preview_width(self, host: QSplitter) -> None:
        """Merkt sich die Breite, wenn jemand den Trenner zieht - je Trenner einmal verbunden."""
        if id(host) in self._width_hosts:
            return
        self._width_hosts.add(id(host))
        # Auch beim Ziehen am Trenner bleibt die Liste so breit. QSplitter haelt
        # die Mindestbreite seiner Kinder ein.
        page = host.widget(0)
        if page is not None:
            page.setMinimumWidth(max(page.minimumWidth(), PREVIEW_LIST_MIN))
        host.splitterMoved.connect(lambda _pos, _index, h=host: self._remember_preview_width(h))

    def _remember_preview_width(self, host: QSplitter) -> None:
        """Nur gezogene Breiten zaehlen, nicht die waehrend einer Fahrt."""
        if self._preview_anim is not None or self._preview.isHidden() or self._preview.parentWidget() is not host:
            return
        self._preview_width = self._preview.width()
        self._qsettings.setValue("preview/width", self._preview_width)

    def _update_preview(self, force: bool = False) -> None:
        """Zeigt das gewaehlte Ticket: sofort aus dem Cache, dann frisch aus Jira.

        Mit gemerktem Stand prueft der Faden nur, ob sich das Ticket geaendert
        hat. force (Refresh-Knopf) holt es in jedem Fall neu.

        Args:
            force:
                True, um den gemerkten Stand zu uebergehen.
        """
        if not self._settings.show_ticket_preview:
            return
        # Jede neue Anfrage entwertet die laufende, auch wenn sie gar nicht abruft.
        self._preview_generation += 1
        page = self._stack.currentIndex()
        if self._preview_host(page) is None:
            # Monat und Jahr haben keine Vorschau. Beim Zurueckwechseln laeuft
            # die Aktualisierung ohnehin (_on_page_changed).
            return
        key, nothing = self._preview_key(page)
        if key is None:
            self._preview.show_placeholder(nothing)
            return
        if self._anonymize:
            # Eine Beschreibung laesst sich nicht sinnvoll anonymisieren.
            self._preview.show_placeholder("Im Screenshot-Modus zeigt die Vorschau keine Inhalte.")
            return
        if not key:
            self._preview.show_placeholder("Manuell erfasst - zu diesem Eintrag gibt es kein Jira-Ticket.")
            return

        cached = self._preview_cache().load(key)
        if cached is not None:
            self._preview.show_data(cached)
        if not self._settings_complete():
            if cached is None:
                self._preview.show_placeholder("Zugang unvollständig - bitte in den Einstellungen hinterlegen.")
            else:
                self._preview.set_note(f"Stand {german_datetime(cached.fetched_at)} - ohne Zugang nicht aktuell")
            return
        if cached is None:
            self._preview.show_placeholder(f"{key} wird geladen ...")
        else:
            self._preview.set_note(f"Stand {german_datetime(cached.fetched_at)} - wird geprüft ...")
        self._start_preview_worker(key, None if force else cached)

    def _preview_key(self, page: int) -> tuple[str | None, str]:
        """Das gewaehlte Ticket einer Seite und der Hinweis ohne Auswahl.

        Returns:
            Nummer oder None ohne Auswahl, bei manuell erfassten Eintraegen "".
        """
        mode = _BOARD_MODES.get(page)
        if page == _PERF_VIEW:
            return self._performance.current_key(), "Kein Ticket gewählt"
        if page == _NEW_VIEW:
            return self._new_tickets.current_key(), "Kein Ticket gewählt"
        if page == _FLOW_VIEW:
            return self._ticket_flow.current_key(), "Klick auf einen Pfeil, dann auf ein Ticket"
        if mode is not None:
            ticket = self._board_view(mode).current_ticket()
            return (ticket.key if ticket is not None else None), "Kein Ticket gewählt"
        entry = self._current_entry
        return (entry.ticket if entry is not None else None), "Kein Eintrag gewählt"

    def _start_preview_worker(self, key: str, cached: TicketPreviewData | None) -> None:
        """Startet den Abruf fuer die Vorschau unter der aktuellen Abruf-Nummer.

        Args:
            key:
                Das Ticket.
            cached:
                Der gemerkte Stand fuer die Pruefung auf Aenderungen, oder None
                fuer einen vollen Abruf.
        """
        generation = self._preview_generation
        worker = TicketPreviewWorker(self._settings, key, self._preview_cache(), cached, self)
        worker.log.connect(self._log.write)
        worker.finished_ok.connect(lambda data, g=generation: self._on_preview_loaded(data, g))
        worker.unchanged.connect(lambda _key, g=generation: self._on_preview_unchanged(g))
        worker.failed.connect(lambda message, g=generation: self._on_preview_failed(message, g))
        # Erst bei QThread.finished freigeben - das eigene Ergebnis-Signal
        # kommt an, waehrend run() noch laeuft.
        worker.finished.connect(self._forget_finished_workers)
        worker.finished.connect(worker.deleteLater)
        self._running_workers.append(worker)
        worker.start()

    def _forget_finished_workers(self) -> None:
        """Nimmt beendete Faeden aus der Liste, auf die closeEvent wartet."""
        self._running_workers = [w for w in self._running_workers if w.isRunning()]

    def _on_preview_loaded(self, data: object, generation: int) -> None:
        """Zeigt ein frisch abgerufenes Ticket - sofern noch dieses gewaehlt ist."""
        if generation != self._preview_generation or not isinstance(data, TicketPreviewData):
            return
        self._preview.show_data(data)

    def _on_preview_unchanged(self, generation: int) -> None:
        """Der gemerkte Stand ist aktuell."""
        if generation != self._preview_generation:
            return
        cached = self._preview.current_data
        if cached is not None:
            self._preview.set_note(f"Stand {german_datetime(cached.fetched_at)} - unverändert")

    def _on_preview_failed(self, message: str, generation: int) -> None:
        """Meldet einen gescheiterten Abruf. Ein gemerkter Stand bleibt stehen."""
        self._log.write(f"Vorschau: {message}", Level.WARNING)
        if generation != self._preview_generation:
            return
        if self._preview.current_data is None:
            self._preview.show_placeholder(message, error=True)
        else:
            self._preview.set_note(f"Aktualisieren fehlgeschlagen: {message}", error=True)

    def _on_row_activated(self, index: QModelIndex) -> None:
        """Doppelklick auf eine Zeile oeffnet die Details.

        Editierbare Zellen (Beschreibung/Stunden manueller Eintraege) bleiben
        ausgenommen - dort startet der Doppelklick die Inline-Bearbeitung.
        """
        if not index.isValid() or index.flags() & Qt.ItemFlag.ItemIsEditable:
            return
        entry = index.data(ENTRY_ROLE)
        if entry is not None:
            self._show_detail(entry)

    def _show_detail(self, entry: WorklogEntry | BoardTicket) -> None:
        """Oeffnet den modalen Detail-Dialog.

        Nimmt einen Zeiteintrag aus der Stundenliste ODER ein Ticket aus
        den Ticket-Ansichten - der Dialog kennt beide Formen und zeigt je
        die passenden Felder.

        Args:
            entry:
                Der anzuzeigende Eintrag.
        """
        TicketDetailDialog(entry, self._display_host(), self).exec()

    def _show_detail_current(self) -> None:
        """Details-Befehl aus Toolbar/Menue: zeigt den gewaehlten Eintrag."""
        if self._current_entry is not None:
            self._show_detail(self._current_entry)
        else:
            self._set_status("Kein Eintrag gewählt.")

    def _toggle_theme(self) -> None:
        """Schaltet zwischen hellem und dunklem Erscheinungsbild um.

        Das Stylesheet haengt an der QApplication, nicht am Fenster - deshalb
        nur melden. Angewandt wird es im Einstiegspunkt.
        """
        self._mode = Mode.LIGHT if self._mode is Mode.DARK else Mode.DARK
        self._settings.theme = self._mode.value
        self._settings.save()
        self._reapply_theme()

    def _zoom(self, direction: int) -> None:
        """Schaltet den Oberflaechen-Zoom eine Stufe hoch (1) oder runter (-1)."""
        try:
            index = SCALES.index(self._settings.ui_scale)
        except ValueError:
            index = SCALES.index(100)
        new_index = max(0, min(len(SCALES) - 1, index + direction))
        self._set_zoom(SCALES[new_index])

    def _zoom_reset(self) -> None:
        """Setzt den Zoom auf 100 %."""
        self._set_zoom(100)

    def _set_zoom(self, percent: int) -> None:
        """Uebernimmt eine Zoomstufe, speichert sie und baut das Theme neu auf."""
        if percent == self._settings.ui_scale:
            return
        self._settings.ui_scale = percent
        self._settings.save()
        set_scale(percent)
        self._reapply_theme()
        self._set_status(f"Zoom {percent} %")

    def _reapply_theme(self) -> None:
        """Faerbt alle selbstgezeichneten Flaechen neu und stoesst den app-weiten
        Palette-/QSS-Neuaufbau an (Erscheinungsbild ODER Akzentfarbe geaendert).

        Die Symbole liegen je Erscheinungsbild in eigenen Dateien vor, die
        selbstgezeichneten Ansichten lesen die Farben beim naechsten Zeichnen.
        """
        self._recolor_toolbar_extras()
        self._calendar.apply_mode(self._mode)
        self._year_view.apply_mode(self._mode)
        self._summary.apply_mode(self._mode)
        self._preview.apply_mode(self._mode)
        self._performance.apply_mode(self._mode)
        self._ticket_flow.apply_mode(self._mode)
        self._busy.apply_mode(self._mode)
        self._recolor_menu_icons()
        # Planzeilen tragen die Akzentfarbe - nach einem Themenwechsel neu setzen.
        self._apply_forecast()
        # Das Protokoll traegt seine Farben als HTML und bleibt sonst stehen.
        self._log.apply_theme()
        self.theme_changed.emit(self._mode.value)

    @property
    def mode(self) -> Mode:
        """Aktuell gewaehltes Erscheinungsbild."""
        return self._mode

    # --- Fensterzustand -------------------------------------------------

    def _restore_geometry(self) -> None:
        """Stellt Fenstergroesse und -zustand der letzten Sitzung her."""
        geometry = self._qsettings.value("window/geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        state = self._qsettings.value("window/state")
        if state is not None:
            # Stellt auch die Sichtbarkeit des Meldungsfensters wieder her.
            self.restoreState(state)
        splitter = self._qsettings.value("board/splitter")
        if splitter is not None:
            self._assigned_board.restore_splitter_state(bytes(splitter))
        preview_splitter = self._qsettings.value("list/preview_splitter")
        if preview_splitter is not None:
            self._list_splitter.restoreState(preview_splitter)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        """Laesst die Beschreibungs-Spalte mitwachsen, wenn ein Viewport waechst.

        Der Viewport-Resize (nicht der Fenster-Resize) traegt die tatsaechliche
        neue Breite - im Fenster-resizeEvent haette die View sie noch nicht. Beide
        Ansichten werden gefuellt: sie teilen sich die Geometrie, und ein
        Identitaetsvergleich mit viewport() ist unter PySide unzuverlaessig (jeder
        Aufruf liefert einen neuen Wrapper um dasselbe C++-Objekt).
        """
        if event.type() == QEvent.Type.Resize and hasattr(self, "_table"):
            self._fill_description(self._table, self._model)
            self._fill_description(self._tree, self._tree_model)
        # Ctrl+Mausrad zoomt wie im Browser - die Tabelle wuerde den Wheel sonst
        # zum Scrollen verbrauchen, deshalb hier abfangen und verschlucken.
        if self._wheel_zoom(event):
            return True
        return super().eventFilter(obj, event)

    def _wheel_zoom(self, event: QEvent) -> bool:
        """Zoomt bei Ctrl+Mausrad; True, wenn das Ereignis verbraucht wurde."""
        if not isinstance(event, QWheelEvent):
            return False
        if not event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            return False
        self._zoom(1 if event.angleDelta().y() > 0 else -1)
        return True

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        """Ctrl+Mausrad zoomt auch ueber Bereichen ohne eigenen Bildlauf."""
        if self._wheel_zoom(event):
            event.accept()
            return
        super().wheelEvent(event)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        """Merkt Fenstergroesse, -zustand und Spaltenbreiten, wartet auf den Faden."""
        self._qsettings.setValue("window/geometry", self.saveGeometry())
        self._qsettings.setValue("window/state", self.saveState())
        self._qsettings.setValue("board/splitter", self._assigned_board.splitter_state())
        # Gemerkt wird der Trenner des Stundenzettels. Steht die Vorschau gerade
        # in einer Ticketliste, haette er nur eine Seite, und der Zustand passte
        # beim naechsten Start nicht mehr.
        self._move_preview_to(self._list_splitter)
        self._qsettings.setValue("list/preview_splitter", self._list_splitter.saveState())
        # Sichtbarkeit des Log-Docks festhalten - auch wenn es ueber sein eigenes
        # X geschlossen wurde (das laeuft nicht ueber toggle_log).
        self._settings.log_visible = self._log.isVisible()
        # Vom Nutzer gezogene Spaltenbreiten und den Log-Zustand dauerhaft sichern.
        self._settings.save()
        # Auf JEDEN laufenden Faden warten, auch auf ueberholte: Qt zerstoert
        # beim Schliessen alle Kinder des Fensters, und ein dabei noch
        # laufender QThread reisst das Programm mit.
        for worker in list(self._running_workers):
            if worker.isRunning():
                worker.wait(3000)
        super().closeEvent(event)
