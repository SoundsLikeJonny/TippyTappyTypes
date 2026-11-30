#      TippyTappyTypes is a minimal typing test software that sits in the corner of your screen while you work!
#      Copyright (C) 2026 Jon Evans
#
#      This program is free software: you can redistribute it and/or modify
#      it under the terms of the GNU General Public License as published by
#      the Free Software Foundation, either version 3 of the License, or
#      (at your option) any later version.
#
#      This program is distributed in the hope that it will be useful,
#      but WITHOUT ANY WARRANTY; without even the implied warranty of
#      MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#      GNU General Public License for more details.
#
#      You should have received a copy of the GNU General Public License
#      along with this program.  If not, see <https://www.gnu.org/licenses/>.
from typing import Optional, Dict, Any, List, Tuple
import os
import time as time_module

from PySide6.QtWidgets import QWidget, QApplication, QMenu
from PySide6.QtCore import Qt, QTimer, Signal, QObject, QEvent, QPoint
from PySide6.QtGui import (
    QFont, QKeyEvent, QPainter, QIcon, QWheelEvent, QKeySequence,
    QFontMetricsF, QPixmap, QColor, QAction,
)

from ui.generated.ui_typing_overlay import Ui_TypingOverlay
from project_info import Info, resource_path
from src.typing_engine import TypingEngine
from src.config import Config
from src.database import Database
from src.character_window import CharacterWindow


WORD_COUNT_OPTIONS: List[int] = [10, 25, 50, 100]
TIME_OPTIONS: List[int] = [15, 30, 60, 120]
QUOTE_OPTIONS: List[str] = ["short", "medium", "long", "extreme"]

MODE_WORDS = "words"
MODE_TIME = "time"
MODE_QUOTES = "quotes"

STATUS_TYPING = "Typing"
STATUS_STOPPED = "Stopped"
STATUS_UNFOCUSED = "Unfocused"
STATUS_UNRESPONSIVE = "Unresponsive"

# WPM is sampled once per second for the graph. The first sample is taken at
# 1 second (not 0) so data points appear across the full duration while
# avoiding the inflated near-zero-time spike of cumulative WPM.
WPM_SAMPLE_INTERVAL = 1.0
WPM_FIRST_SAMPLE_AT = 1.0

# (label, config key, default combo, description) for the about panel.
_KEY_ROWS = [
    ("Increase Opacity", "hotkey_increase_opacity", "Alt+Up", "Increase background opacity"),
    ("Decrease Opacity", "hotkey_decrease_opacity", "Alt+Down", "Decrease background opacity"),
    ("Toggle Stats Bar", "hotkey_toggle_stats", "`", "Show/hide the stats bar"),
    ("Toggle About Panel", "hotkey_toggle_about", "/", "Show/hide commands & version info"),
    ("Cycle Word Pool Up", "hotkey_cycle_test_up", "Ctrl+Up", "Change which typing word pool is used (up)."),
    ("Cycle Word Pool Down", "hotkey_cycle_test_down", "Ctrl+Down", "Change which typing word pool is used (down)"),
    ("Switch Mode Left", "hotkey_cycle_mode_left", "Left", "Previous mode (Words/Time/Quotes)"),
    ("Switch Mode Right", "hotkey_cycle_mode_right", "Right", "Next mode (Words/Time/Quotes)"),
    ("Cycle Option Up", "hotkey_cycle_option_up", "Up", "Previous option within the mode"),
    ("Cycle Option Down", "hotkey_cycle_option_down", "Down", "Next option within the mode"),
    ("Previous Theme", "hotkey_cycle_theme_left", "Alt+Left", "Apply the previous color theme"),
    ("Next Theme", "hotkey_cycle_theme_right", "Alt+Right", "Apply the next color theme"),
]


def _esc(text: str) -> str:
    """Escape text for Qt rich text."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _escape_char(char: str) -> str:
    """Return the HTML-safe form of one character."""
    if char == " ":
        return "&nbsp;"
    if char == "<":
        return "&lt;"
    if char == ">":
        return "&gt;"
    if char == "&":
        return "&amp;"
    return char


class ChildEventFilter(QObject):
    """Intercepts mouse/wheel events on child widgets for Alt+drag and wheel forwarding."""

    def __init__(self, overlay: "TypingOverlay") -> None:
        super().__init__(overlay)
        self.overlay = overlay

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        t = event.type()
        if t == QEvent.Type.MouseButtonPress:
            return self._handle_press(obj, event)
        if t == QEvent.Type.MouseMove:
            return self._handle_move(event)
        if t == QEvent.Type.MouseButtonRelease:
            return self._handle_release()
        return self._handle_hover(t, event)

    def _handle_press(self, obj: QObject, event: QEvent) -> bool:
        """Handle mode-label and update-badge clicks, then start a drag."""
        if obj in (self.overlay.ui.label_wordCount,
                   self.overlay.ui.label_timedTest,
                   self.overlay.ui.label_quoteTest):
            if not (event.modifiers() & Qt.AltModifier):
                self.overlay._handle_mode_label_click(obj)
                return True
        if obj in (self.overlay.ui.label_update, self.overlay.ui.label_version):
            if not (event.modifiers() & Qt.AltModifier):
                self.overlay._on_update_clicked()
                return True
        self.overlay.dragging = True
        self.overlay.drag_start_pos = (
            event.globalPosition().toPoint() - self.overlay.pos()
        )
        return True

    def _handle_move(self, event: QEvent) -> bool:
        """Drag the overlay while the mouse button is held."""
        if not self.overlay.dragging:
            return False
        self.overlay.move(
            event.globalPosition().toPoint() - self.overlay.drag_start_pos
        )
        return True

    def _handle_release(self) -> bool:
        """End a drag."""
        if not self.overlay.dragging:
            return False
        self.overlay.dragging = False
        self.overlay.drag_start_pos = None
        return True

    def _handle_hover(self, t, event: QEvent) -> bool:
        """Forward wheel events and track hover state."""
        if t == QEvent.Type.Wheel:
            self.overlay.wheelEvent(event)
            return True
        if t == QEvent.Type.Enter:
            self.overlay._set_hovering(True)
        elif t == QEvent.Type.Leave:
            self.overlay._set_hovering(False)
        return False


class TypingOverlay(QWidget):
    test_completed: Signal = Signal(dict)
    personal_best: Signal = Signal(dict)
    update_requested: Signal = Signal()
    settings_requested: Signal = Signal()
    quit_requested: Signal = Signal()

    def __init__(
        self,
        config: Config,
        database: Database,
        user_email: Optional[str]
    ) -> None:
        super().__init__()
        self._init_ui()
        self._init_state(config, database, user_email)
        self._create_character()
        self._setup_window()
        self._apply_config()
        self._update_position()
        self._load_problem_stats()
        self._start_new_test()
        self._connect_mode_label_clicks()
        self._original_height: int = self.height()
        self._init_timers()
        self._init_about()
        self._resize_to_fit()
        self._init_character_display()

    def _init_ui(self) -> None:
        """Build the generated UI and guarantee the toggleable wrappers exist."""
        self.ui = Ui_TypingOverlay()
        self.ui.setupUi(self)
        self._ensure_widget_wrappers()

    def _init_state(
        self,
        config: Config,
        database: Database,
        user_email: Optional[str]
    ) -> None:
        """Store the injected dependencies and reset per-session state."""
        self._init_deps(config, database, user_email)
        self.showing_results = False
        self.display_word_start = 0
        self.current_test_name = "Default"
        self.dragging = False
        self.drag_start_pos = None
        self.quit_prompt_active = False
        self._pending_update_url = ""
        self._pending_update_version = ""
        self._init_mode_state()
        self._init_pause_state()
        self._init_wpm_state()
        self._init_pr_state()
        self._child_filter = ChildEventFilter(self)

    def _init_deps(
        self,
        config: Config,
        database: Database,
        user_email: Optional[str]
    ) -> None:
        """Store the injected dependencies and create the engine."""
        self.config: Config = config
        self.database: Database = database
        self.user_email: Optional[str] = user_email
        self.engine: TypingEngine = TypingEngine()

    def _init_mode_state(self) -> None:
        """Restore the saved mode and option indices."""
        saved_mode = self.config.get("active_mode", MODE_WORDS)
        if saved_mode not in (MODE_WORDS, MODE_TIME, MODE_QUOTES):
            saved_mode = MODE_WORDS
        self.active_mode: str = saved_mode
        self.word_count_index: int = self.config.get("word_count_index", 2)
        self.time_index: int = self.config.get("time_index", 1)
        self.quote_index: int = self.config.get("quote_index", 0)
        self.current_quote_author: str = ""

    def _init_pause_state(self) -> None:
        """Reset the pause clock and status text."""
        self.paused: bool = False
        self.paused_elapsed: float = 0.0
        self.last_keypress_time: float = time_module.time()
        self.status_text: str = ""
        self.status_anim_frame: int = 0

    def _init_wpm_state(self) -> None:
        """Reset the WPM sample buffer and graph toggle."""
        self.wpm_samples: List[Tuple[float, float]] = []
        self._show_graph: bool = False
        self._hovering: bool = False

    def _init_pr_state(self) -> None:
        """Reset the personal-best cache and flash timer."""
        self._pr_cache: Dict[str, float] = {}
        self._pr_flash_on: bool = False
        self._pr_flash_remaining: int = 0
        self.pr_flash_timer = QTimer()
        self.pr_flash_timer.setInterval(120)
        self.pr_flash_timer.timeout.connect(self._on_pr_flash_tick)
        self._load_personal_bests()

    def _init_timers(self) -> None:
        """Start the stats, status and theme-banner timers."""
        self.stats_timer = QTimer()
        self.stats_timer.timeout.connect(self._update_stats_display)
        self.stats_timer.start(100)
        self.status_timer = QTimer()
        self.status_timer.timeout.connect(self._check_status)
        self.status_timer.start(500)
        self.theme_banner_timer = QTimer()
        self.theme_banner_timer.setSingleShot(True)
        self.theme_banner_timer.timeout.connect(self._clear_theme_banner)
        self._theme_banner_showing = False
        self._status_frames: List[QPixmap] = []
        self._status_anim_index: int = 0
        self._load_status_frames()

    def _init_about(self) -> None:
        """Fill the keys and version labels."""
        self._update_keys_label()
        self._update_version_label()

    def _create_character(self) -> None:
        """Create the character window so its width can size the overlay gutter."""
        self.character = CharacterWindow(self.config, self)
        self.character.clicked.connect(self._toggle_visibility)
        self.character.context_menu_requested.connect(self._show_character_menu)

    def _init_character_display(self) -> None:
        """Align and show the character once the overlay geometry is final."""
        self.character.align_to(self.geometry())
        self.character.show()
        self.character.raise_()

    def _ensure_widget_wrappers(self) -> None:
        """Guarantee widget_details/widget_about exist after setupUi.

        The .ui file can be hand-edited to put the details/about layouts into
        the main layout as bare layouts (no QWidget wrapper). A bare layout
        cannot be shown/hidden, so at runtime we reparent each bare layout
        into a fresh QWidget and swap it back into the main layout. This keeps
        the ` and / toggles working regardless of the .ui file's state.
        """
        self._wrap_layout("widget_details", "horizontalBox_details", True)
        self._wrap_layout("widget_about", "verticalLayout_about", False)

    def _wrap_layout(self, name: str, layout_name: str, visible: bool) -> None:
        """Reparent a bare layout into a fresh QWidget inside the main layout."""
        if getattr(self.ui, name, None) is not None:
            return  # already wrapped
        layout = getattr(self.ui, layout_name, None)
        main_layout = getattr(self.ui, "verticalLayout", None)
        if layout is None or main_layout is None:
            return  # nothing to wrap (or layout already placed)
        if not main_layout.findChild(type(layout), layout.objectName()):
            return  # layout no longer belongs to the main layout
        widget = QWidget(self)
        widget.setObjectName(name)
        widget.setVisible(visible)
        layout.setParent(widget)
        widget.setLayout(layout)
        self._swap_layout(main_layout, layout, widget)
        setattr(self.ui, name, widget)

    @staticmethod
    def _swap_layout(main_layout, layout, widget) -> None:
        """Replace a bare layout with the wrapped widget in the main layout."""
        index = main_layout.indexOf(layout)
        if index >= 0:
            main_layout.removeItem(layout)
            main_layout.insertWidget(index, widget)

    # ------------------------------------------------------------------
    # Setup
    # ------------------------------------------------------------------

    def _setup_window(self) -> None:
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool
        )
        favicon_path = resource_path("resources/favicon.PNG")
        if os.path.exists(favicon_path):
            self.setWindowIcon(QIcon(favicon_path))
        self.setAttribute(Qt.WA_TranslucentBackground)
        self._install_child_filter()

    def _install_child_filter(self) -> None:
        for child in self.findChildren(QWidget):
            child.installEventFilter(self._child_filter)

    def _connect_mode_label_clicks(self) -> None:
        # Clicking a label for a mode that is NOT active switches to that mode.
        # Clicking the label of the CURRENTLY active mode cycles its option.
        # Handled via ChildEventFilter so drag support stays intact.
        pass

    def _handle_mode_label_click(self, label) -> None:
        mode = {
            self.ui.label_wordCount: MODE_WORDS,
            self.ui.label_timedTest: MODE_TIME,
            self.ui.label_quoteTest: MODE_QUOTES,
        }.get(label)
        if mode is None:
            return
        if self.active_mode != mode:
            self._set_active_mode(mode)
            if self.engine.start_time is None:
                self._start_new_test()
        else:
            self._cycle_mode_option(mode, 1)

    # ------------------------------------------------------------------
    # About panel (keys + version)
    # ------------------------------------------------------------------

    def _update_keys_label(self) -> None:
        """Fill label_keys with a nicely formatted key-command table."""
        secondary = self.config.get("typed_color", "#8b047e")
        self.ui.label_keys.setText(self._keys_table(secondary))
        self.ui.label_keys.setTextFormat(Qt.RichText)

    def _keys_table(self, secondary: str) -> str:
        """Return the rich-text key table for the about panel."""
        header = (
            f'<tr style="color:{secondary};font-weight:bold;">'
            f'<td align="left">Key</td>'
            f'<td align="left">Command Name</td>'
            f'<td align="left">What the Command Does</td>'
            f'</tr>'
        )
        body = [self._key_row(row, secondary) for row in _KEY_ROWS]
        return (
            f'<table cellspacing="0" cellpadding="2" style="border-collapse:collapse;">'
            f'{header}{"".join(body)}'
            f'</table>'
        )

    def _key_row(self, row, secondary: str) -> str:
        """Return one rich-text row for a key binding."""
        name, key, default, desc = row
        combo = self.config.get(key, default)
        return (
            f'<tr style="color:{secondary};">'
            f'<td align="left" style="padding-right:24px;">{_esc(combo)}</td>'
            f'<td align="left" style="padding-right:24px;">{_esc(name)}</td>'
            f'<td align="left">{_esc(desc)}</td>'
            f'</tr>'
        )

    def _update_version_label(self) -> None:
        """Fill label_version with version and author info."""
        secondary = self.config.get("typed_color", "#8b047e")
        if self._pending_update_version:
            self._set_update_version_text(secondary)
        else:
            self._set_plain_version_text(secondary)
        self.ui.label_version.setTextFormat(Qt.RichText)
        # Reset click handler to "no update" state
        self.ui.label_version.mousePressEvent = None

    def _set_update_version_text(self, secondary: str) -> None:
        """Show the version plus a clickable update notice."""
        text = (
            f'<span style="color:{secondary};font-weight:bold;text-decoration:underline;">'
            f'{Info.PROJECT_TITLE} v{Info.VERSION}</span>'
            f' &mdash; {Info.COMPANY}<br>'
            f'<span style="color:{secondary};">Update available: v{self._pending_update_version}'
            f' — click to update</span>'
        )
        self.ui.label_version.setCursor(Qt.PointingHandCursor)
        self.ui.label_version.setToolTip(
            f"Click to install TippyTappyTypes {self._pending_update_version}"
        )
        self.ui.label_version.setText(text)

    def _set_plain_version_text(self, secondary: str) -> None:
        """Show the version with no update notice."""
        text = (
            f'<span style="color:{secondary};">{Info.PROJECT_TITLE} v{Info.VERSION}</span>'
            f' &mdash; {Info.COMPANY}'
        )
        self.ui.label_version.setCursor(Qt.ArrowCursor)
        self.ui.label_version.setToolTip("")
        self.ui.label_version.setText(text)

    def _toggle_about(self) -> None:
        if self.engine.start_time is not None or self.showing_results:
            return
        about = self._get_widget("widget_about")
        if about is None:
            return
        about.setVisible(not about.isVisible())
        self._resize_to_fit()

    def _get_widget(self, name: str) -> Optional[QWidget]:
        """Safely resolve a child widget from the generated UI.

        Returns None when the widget is missing from the .ui file, so the
        overlay keeps working even after manual .ui edits.
        """
        return getattr(self.ui, name, None)

    def _resize_to_fit(self) -> None:
        """Fit the height to the visible widgets and re-size the character gutter.

        The character's width follows the overlay height, so the gutter has to
        be recomputed here rather than once in _apply_config: the height is
        decided by the visible widgets, and a stale gutter would leave a seam
        between the character and the text.
        """
        height = self._target_height()
        self._set_gutter(self._character_width(height))
        self.setFixedSize(self._typing_width() + self._gutter, height)
        self._update_display()
        self.update()

    def _typing_width(self) -> int:
        """Configured width of the typing area, excluding the character gutter."""
        return self.config.get("typing_width", 600)

    def _target_height(self) -> int:
        """Return the height needed by the currently visible widgets."""
        details = self._get_widget("widget_details")
        about = self._get_widget("widget_about")
        graph = self._get_widget("widget_wpm_graph")
        if about is not None and about.isVisible():
            return self.ui.verticalLayout.sizeHint().height()
        target = self.ui.verticalLayout.spacing()
        if details is not None and details.isVisible():
            target += details.sizeHint().height()
        if graph is not None and graph.isVisible():
            target += graph.sizeHint().height()
        else:
            target += self.ui.label_text.sizeHint().height()
        return max(40, target)

    def _apply_config(self) -> None:
        font_family: str = self.config.get("font_family", "Consolas")
        font_size: int = self.config.get("font_size", 10)
        self.ui.label_text.setFont(QFont(font_family, font_size))
        self._apply_text_style()
        self._resize_to_fit()

    def _character_width(self, height: int) -> int:
        """Width the character occupies on the overlay's left edge."""
        character = getattr(self, "character", None)
        if character is None:
            return 0
        return character.gutter_width(height)

    def _set_gutter(self, width: int) -> None:
        """Reserve the overlay's left edge for the character."""
        self._gutter = width
        self.ui.verticalLayout.setContentsMargins(width, 0, 0, 0)

    def _apply_text_style(self) -> None:
        """Apply the border and alignment settings to the text label."""
        show_border: bool = self.config.get("show_border", False)
        border_style = "2px solid white" if show_border else "none"
        self.ui.label_text.setStyleSheet(
            f"padding: 5px; background: transparent; border: {border_style};"
        )
        self._apply_alignment()

    def _apply_alignment(self) -> None:
        """Align the text, keeping it fixed per word when move_per_word is on."""
        move_per_word: bool = self.config.get("move_per_word", False)
        text_align: str = self.config.get("text_align", "center")
        if move_per_word:
            # Keep the text visually fixed for the current word: no
            # caret-fixing padding, which would scroll the text per char.
            self.ui.label_text.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        elif text_align == "left":
            self.ui.label_text.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        else:
            self.ui.label_text.setAlignment(Qt.AlignCenter)

    def _update_position(self) -> None:
        """Move the overlay to the saved position, or center it if none saved."""
        screen = QApplication.primaryScreen().geometry()
        x, y = self._clamped_position(screen)
        self.move(x, y)
        self._update_display()

    def _clamped_position(self, screen) -> Tuple[int, int]:
        """Return the saved position clamped to the screen, or the centre."""
        w, h = self.width(), self.height()
        saved_x = self.config.get("position_x", None)
        saved_y = self.config.get("position_y", None)
        if saved_x is None or saved_y is None:
            return (screen.width() - w) // 2, (screen.height() - h) // 2
        # Clamp to the visible screen so the overlay can't be lost
        # off-screen after a resolution change.
        x = max(screen.left(), min(saved_x, screen.right() - w + 1))
        y = max(screen.top(), min(saved_y, screen.bottom() - h + 1))
        return x, y

    def _save_position(self) -> None:
        """Persist the current overlay position to config."""
        pos = self.pos()
        self.config.set("position_x", pos.x())
        self.config.set("position_y", pos.y())
        self.config.save()

    def moveEvent(self, event) -> None:
        """Remember the overlay position whenever it is moved."""
        super().moveEvent(event)
        if getattr(self, "config", None) is not None:
            self._save_position()
        character = getattr(self, "character", None)
        if character is not None:
            character.align_to(self.geometry())

    def resizeEvent(self, event) -> None:
        """Keep the character window touching the overlay after a resize."""
        super().resizeEvent(event)
        character = getattr(self, "character", None)
        if character is not None:
            character.align_to(self.geometry())

    def closeEvent(self, event) -> None:
        """Close the companion character window with the overlay."""
        character = getattr(self, "character", None)
        if character is not None:
            character.close()
        super().closeEvent(event)

    def toggle_visibility(self) -> None:
        """Public entry point for showing or hiding the overlay."""
        self._toggle_visibility()

    def _toggle_visibility(self) -> None:
        """Show or hide the overlay, driven by a click on the character."""
        if self.isVisible():
            self.hide()
            return
        self._show_aligned()

    def _show_aligned(self) -> None:
        """Show the overlay with the character re-aligned on its left edge."""
        character = getattr(self, "character", None)
        if character is not None:
            character.align_to(self.geometry())
        self.show()
        self.activateWindow()
        self.setFocus()
        if character is not None:
            character.raise_()

    def _show_character_menu(self, global_pos: QPoint) -> None:
        """Show the character's context menu at the click position."""
        self._build_character_menu().exec(global_pos)

    def _build_character_menu(self) -> QMenu:
        """Build the context menu shown by a right-click on the character."""
        menu = QMenu(self)
        self._add_menu_action(menu, "New Test", self._start_new_test)
        self._add_menu_action(menu, "Toggle Typing Window", self._toggle_visibility)
        self._add_menu_action(menu, "Settings", self.settings_requested.emit)
        menu.addSeparator()
        self._add_menu_action(menu, "Quit", self.quit_requested.emit)
        return menu

    def _add_menu_action(self, menu: QMenu, label: str, slot) -> None:
        """Add a labelled action to a menu and connect it to a slot."""
        action = QAction(label, menu)
        action.triggered.connect(slot)
        menu.addAction(action)

    def _load_problem_stats(self) -> None:
        """Load the problem characters and n-grams that seed Error Gen."""
        self._load_problem_chars()
        self._load_problem_ngrams()

    def _load_problem_chars(self) -> None:
        stats: Dict[str, Any] = self.database.get_stats(self.user_email)
        self.problem_chars: list = [
            row[0] for row in stats.get("problem_chars", [])
            if len(row) >= 3 and row[2] > 0 and row[1] / row[2] > 0.2
        ]

    def _load_problem_ngrams(self) -> None:
        stats: Dict[str, Any] = self.database.get_ngram_stats(self.user_email)
        self.problem_ngrams: list = [
            row[0] for row in stats.get("problem_ngrams", [])
            if len(row) >= 3 and row[2] > 0 and row[1] / row[2] > 0.2
        ]

    def _is_error_gen_test(self) -> bool:
        """True when the active word pool is the built-in Error Gen pool."""
        typing_tests: list = self.config.get("typing_tests", [{"name": "Default", "text": ""}])
        active_test: int = min(self.config.get("active_test", 0), len(typing_tests) - 1)
        test = typing_tests[active_test]
        return test.get("category") == "error_gen" or test.get("name") == "Error Gen"

    def _error_gen_corpus(self) -> list:
        """Collect English words from all word pools to train the Error Gen model."""
        words: list = list(self.engine.COMMON_WORDS)
        for test in self.config.get("typing_tests", []):
            text = test.get("text", "")
            if text and test.get("category") != "error_gen":
                words.extend(w for w in text.split() if w.isalpha())
        return words

    # ------------------------------------------------------------------
    # Mode selector
    # ------------------------------------------------------------------

    def _set_active_mode(self, mode: str) -> None:
        self.active_mode = mode
        self._update_mode_labels()
        self._persist_state()

    def _cycle_active_mode(self, direction: int) -> None:
        modes = [MODE_WORDS, MODE_TIME, MODE_QUOTES]
        idx = modes.index(self.active_mode)
        self.active_mode = modes[(idx + direction) % len(modes)]
        self._update_mode_labels()
        self._persist_state()
        if self.engine.start_time is None:
            self._start_new_test()

    def _cycle_mode_option(self, mode: str, direction: int = 1) -> None:
        self.active_mode = mode
        if mode == MODE_WORDS:
            self.word_count_index = (self.word_count_index + direction) % len(WORD_COUNT_OPTIONS)
        elif mode == MODE_TIME:
            self.time_index = (self.time_index + direction) % len(TIME_OPTIONS)
        elif mode == MODE_QUOTES:
            self.quote_index = (self.quote_index + direction) % len(QUOTE_OPTIONS)
        self._update_mode_labels()
        self._persist_state()
        if self.engine.start_time is None:
            self._start_new_test()

    def _cycle_theme(self, direction: int) -> None:
        """Apply the next/previous saved color theme and show its name briefly."""
        themes: list = self.config.get_themes()
        if not themes:
            return
        idx = (self._current_theme_index(themes) + direction) % len(themes)
        theme = themes[idx]
        self._apply_theme_colors(theme)
        self._refresh_themed_labels(theme)
        self._update_display()
        self._update_mode_labels()
        self.update()  # repaint background with new window color
        self._sync_graph_colors(theme)
        self._show_theme_banner(theme)
        character = getattr(self, "character", None)
        if character is not None:
            character.apply_theme()

    def _current_theme_index(self, themes: list) -> int:
        """Return the index of the theme matching the current colors, or 0."""
        current = {
            "primary": self.config.get("untyped_color", "#808080"),
            "secondary": self.config.get("typed_color", "#8b047e"),
            "error": self.config.get("error_color", "#FF0000"),
            "window": self.config.get("window_color", "#000000"),
        }
        return next(
            (i for i, t in enumerate(themes)
             if all(t.get(k) == v for k, v in current.items())),
            0,
        )

    def _apply_theme_colors(self, theme: dict) -> None:
        """Persist a theme's four colors."""
        self.config.set("untyped_color", theme.get("primary", "#808080"))
        self.config.set("typed_color", theme.get("secondary", "#8b047e"))
        self.config.set("error_color", theme.get("error", "#FF0000"))
        self.config.set("window_color", theme.get("window", "#000000"))
        self.config.save()

    def _refresh_themed_labels(self, theme: dict) -> None:
        """Re-render the labels whose color is baked into their content."""
        if self.ui.label_update.isVisible():
            self._render_update_icon(theme.get("secondary", "#aaaaaa"))
        if self.ui.label_keys.isVisible():
            self._update_keys_label()
        if self.ui.label_version.isVisible():
            self._update_version_label()

    def _sync_graph_colors(self, theme: dict) -> None:
        """Keep the WPM graph's line colors in sync with the active theme."""
        graph = self._get_widget("widget_wpm_graph")
        if graph is not None and graph.isVisible():
            graph.set_colors(
                theme.get("primary", "#808080"),
                theme.get("window", "#000000"),
            )

    def _show_theme_banner(self, theme: dict) -> None:
        """Show the theme name in the status label for two seconds."""
        self._theme_banner_showing = True
        self.ui.label_status.setText(
            f'<span style="color:{theme.get("secondary", "#8b047e")};'
            f'font-size:9px;font-weight:bold;">{theme["name"]}</span>'
        )
        self.theme_banner_timer.start(2000)

    def _clear_theme_banner(self) -> None:
        self._theme_banner_showing = False
        self._set_status("")  # status timer will repopulate if a test is active

    def _update_mode_labels(self) -> None:
        secondary: str = self.config.get("typed_color", "#8b047e")
        dim: str = "#555555"

        wc = WORD_COUNT_OPTIONS[self.word_count_index]
        ti = TIME_OPTIONS[self.time_index]
        qi = QUOTE_OPTIONS[self.quote_index]

        def styled(text: str, active: bool) -> str:
            color = secondary if active else dim
            weight = "bold" if active else "normal"
            return f'<span style="color:{color}; font-weight:{weight};">{text}</span>'

        self.ui.label_wordCount.setText(styled(f"W: {wc}", self.active_mode == MODE_WORDS))
        self.ui.label_timedTest.setText(styled(f"T: {ti}s", self.active_mode == MODE_TIME))
        self.ui.label_quoteTest.setText(styled(f"Q: {qi}", self.active_mode == MODE_QUOTES))

    # ------------------------------------------------------------------
    # Test management
    # ------------------------------------------------------------------

    def _start_new_test(self, force_random: bool = False) -> None:
        self._reset_test_state()
        active_test = self._pick_active_test(force_random)
        typing_tests = self.config.get("typing_tests", [{"name": "Default", "text": ""}])
        custom_text: str = typing_tests[active_test].get("text", "")
        self.current_test_name = typing_tests[active_test]["name"]
        if self.active_mode == MODE_QUOTES:
            self._load_quote()
        else:
            self._generate_test_text(custom_text)
        self._update_display()
        self._update_mode_labels()
        self._update_cursor_visibility()
        self._resize_to_fit()

    def _reset_test_state(self) -> None:
        """Clear the results, pause clock, WPM samples and graph."""
        self.showing_results = False
        self.display_word_start = 0
        self.paused = False
        self.paused_elapsed = 0.0
        self.last_keypress_time = time_module.time()
        self.wpm_samples = []
        self._show_graph = False
        self._stop_pr_flash()
        graph = self._get_widget("widget_wpm_graph")
        if graph is not None:
            graph.setVisible(False)
            graph.clear()
        self.ui.label_text.setVisible(True)

    def _pick_active_test(self, force_random: bool) -> int:
        """Return the index of the word pool to use for this test."""
        typing_tests: list = self.config.get("typing_tests", [{"name": "Default", "text": ""}])
        if force_random or self.config.get("use_random", False):
            import random
            return random.randint(0, len(typing_tests) - 1)
        return min(self.config.get("active_test", 0), len(typing_tests) - 1)

    def _generate_test_text(self, custom_text: str) -> None:
        """Generate the engine text for a words or time test."""
        if self.active_mode == MODE_TIME:
            # Generate enough words so even a 300 WPM typist can't finish
            # in the allotted time. 300 WPM = 300 words/min.
            time_limit: int = TIME_OPTIONS[self.time_index]
            word_count = int((time_limit / 60.0) * 300 * 1.5) + 50
        else:
            word_count = WORD_COUNT_OPTIONS[self.word_count_index]
        self._generate_pool_text(word_count, custom_text)

    def _generate_pool_text(self, word_count: int, custom_text: str) -> None:
        """Generate Error Gen or normal pool text for the given word count."""
        if self._is_error_gen_test():
            self.engine.generate_error_gen_text(
                word_count,
                self.problem_chars[:5] if self.problem_chars else None,
                self.problem_ngrams[:20] if self.problem_ngrams else None,
                self._error_gen_corpus(),
            )
        else:
            self.engine.generate_text(
                word_count,
                self.problem_chars[:5] if self.problem_chars else None,
                custom_text
            )

    def _quote_length(self, text: str) -> str:
        """Classify a quote by its character count into a length bucket."""
        n = len(text)
        if n < 100:
            return "short"
        if n < 200:
            return "medium"
        if n < 300:
            return "long"
        return "extreme"

    def _load_quote(self) -> None:
        """Pick a random quote matching the selected length and load it."""
        import random
        quotes: list = self.config.get_quotes()
        length: str = QUOTE_OPTIONS[self.quote_index]
        pool = [q for q in quotes if self._quote_length(q.get("text", "")) == length]
        quote = random.choice(pool or quotes)
        self._reset_engine_text(quote.get("text", ""))
        self.current_quote_author = quote.get("author", "")
        self.current_test_name = f"Quote ({length})"

    def _reset_engine_text(self, text: str) -> None:
        """Load text into the engine and clear its per-test state."""
        self.engine.text = text
        self.engine.position = 0
        self.engine.mistakes = {}
        self.engine.error_positions = []
        self.engine.start_time = None
        self.engine.end_time = None
        self.engine.total_chars = 0
        self.engine.error_count = 0

    def _extend_timed_buffer(self) -> None:
        """Append more random words to the engine text so a timed test never ends early."""
        extra_words = self._extra_words(100)
        self.engine.text += " " + " ".join(extra_words)
        self.engine.end_time = None

    def _extra_words(self, count: int) -> List[str]:
        """Return more words for the active pool."""
        import random
        typing_tests: list = self.config.get("typing_tests", [{"name": "Default", "text": ""}])
        active_test: int = min(self.config.get("active_test", 0), len(typing_tests) - 1)
        custom_text: str = typing_tests[active_test].get("text", "")
        if self._is_error_gen_test():
            return self.engine.generate_error_gen_words(
                count,
                self.problem_chars[:5] if self.problem_chars else None,
                self.problem_ngrams[:20] if self.problem_ngrams else None,
                self._error_gen_corpus(),
            )
        if custom_text and custom_text.strip():
            return random.choices(custom_text.strip().split(), k=count)
        return random.choices(self.engine.COMMON_WORDS, k=count)

    def _check_timed_buffer(self) -> None:
        """Extend the buffer when fewer than 10 words remain ahead of the cursor."""
        remaining_text = self.engine.text[self.engine.position:]
        words_remaining = len(remaining_text.split())
        if words_remaining <= 10:
            self._extend_timed_buffer()

    def _persist_state(self) -> None:
        """Save the current test mode, its option index, and active word pool
        so they are restored on the next app launch."""
        self.config.set("active_mode", self.active_mode)
        self.config.set("word_count_index", self.word_count_index)
        self.config.set("time_index", self.time_index)
        self.config.set("quote_index", self.quote_index)
        self.config.set("active_test", self.config.get("active_test", 0))
        self.config.save()

    def _cycle_active_test(self, direction: int) -> None:
        # Word pools (including Error Gen) only apply to Word/Time tests.
        if self.active_mode not in (MODE_WORDS, MODE_TIME):
            return
        typing_tests: list = self.config.get("typing_tests", [{"name": "Default", "text": ""}])
        active_test: int = self.config.get("active_test", 0)
        active_test = (active_test + direction) % len(typing_tests)
        self.config.set("active_test", active_test)
        self.config.save()
        self._start_new_test()

    # ------------------------------------------------------------------
    # Display
    # ------------------------------------------------------------------

    def _word_start_at(self, char_index: int) -> int:
        """Start index of the word containing the character at char_index."""
        if char_index <= 0:
            return 0
        scan = char_index
        while scan > 0 and self.engine.text[scan - 1] != " ":
            scan -= 1
        return scan

    def _update_display(self) -> None:
        if self.showing_results or self.quit_prompt_active:
            return
        colors = self._display_colors()
        pos: int = self.engine.position
        text: str = self.engine.text
        visible_start, visible_end, caret_col = self._visible_range(pos, text)
        html_parts = [
            self._char_html(i, text[i], pos, colors)
            for i in range(visible_start, visible_end)
        ]
        self._apply_display_alignment(html_parts, pos, visible_start, caret_col)
        self.ui.label_text.setText("".join(html_parts))

    def _display_colors(self) -> dict:
        """Return the colors used to render the text."""
        return {
            "untyped": self.config.get("untyped_color", "#808080"),
            "typed": self.config.get("typed_color", "#8b047e"),
            "error": self.config.get("error_color", "#FF0000"),
            "window": self.config.get("window_color", "#000000"),
            "align": self.config.get("text_align", "center"),
        }

    def _visible_range(self, pos: int, text: str) -> Tuple[int, int, int]:
        """Return (visible_start, visible_end, caret_col) for the caret position."""
        move_per_word: bool = self.config.get("move_per_word", False)
        text_align: str = self.config.get("text_align", "center")
        if move_per_word:
            # Move-per-word: anchor the view on the start of the word being
            # typed so the whole word (and its trailing space) stays in place.
            anchor = max(0, self.display_word_start)
            if anchor > pos:
                anchor = pos  # never anchor ahead of the caret
            return max(0, anchor - 4), min(len(text), anchor + 60), 0
        if text_align == "left":
            # Caret stays at a fixed column; the text scrolls as you type.
            return max(0, pos - 5), min(len(text), pos + 60), 5
        return max(0, pos - 30), min(len(text), pos + 30), 0

    def _char_html(self, i: int, char: str, pos: int, colors: dict) -> str:
        """Return the rich-text span for one character."""
        dc = _escape_char(char)
        if i < pos:
            if i in self.engine.error_positions:
                return self._error_html(char, dc, colors["error"])
            return f'<span style="color:{colors["typed"]}">{dc}</span>'
        if i == pos:
            return (
                f'<span style="color:{colors["window"]};'
                f'background-color:{colors["typed"]};font-weight:bold;">{dc}</span>'
            )
        return f'<span style="color:{colors["untyped"]}">{dc}</span>'

    @staticmethod
    def _error_html(char: str, dc: str, error_color: str) -> str:
        """Return the span for a mistyped character."""
        if char == " ":
            # A space error is invisible as text, so highlight the
            # background with the error color instead.
            return (
                f'<span style="color:{error_color};'
                f'background-color:{error_color};">{dc}</span>'
            )
        return f'<span style="color:{error_color}">{dc}</span>'

    def _apply_display_alignment(self, html_parts, pos, visible_start, caret_col) -> None:
        """Align the label and pad the start so the caret stays put."""
        move_per_word: bool = self.config.get("move_per_word", False)
        text_align: str = self.config.get("text_align", "center")
        if move_per_word:
            # Keep the text visually fixed for the current word: no
            # caret-fixing padding, which would scroll the text per char.
            self.ui.label_text.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        elif text_align == "left":
            self._pad_left(html_parts, pos, visible_start, caret_col)
        elif text_align == "center":
            self._pad_center(html_parts, pos, visible_start)

    def _pad_left(self, html_parts, pos, visible_start, caret_col) -> None:
        """Keep the caret at a fixed column by padding the window start."""
        self.ui.label_text.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        pad_cols = caret_col - (pos - visible_start)
        if pad_cols > 0:
            html_parts.insert(0, "&nbsp;" * pad_cols)

    def _pad_center(self, html_parts, pos, visible_start) -> None:
        """Pad the start so the caret lands at the label's horizontal centre."""
        self.ui.label_text.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        before = self.engine.text[visible_start:pos]
        fm = QFontMetricsF(self.ui.label_text.font())
        width_before = fm.horizontalAdvance(before)
        contents = self.ui.label_text.contentsRect()
        center_x = contents.x() + contents.width() / 2.0
        space_width = fm.horizontalAdvance(" ")
        pad = max(0, int((center_x - width_before) / space_width))
        if pad > 0:
            html_parts.insert(0, "&nbsp;" * pad)

    def _show_quit_prompt(self) -> None:
        self.quit_prompt_active = True
        untyped_color = self.config.get("untyped_color", "#808080")
        secondary = self.config.get("typed_color", "#8b047e")
        # Always show the prompt: hide the graph (if visible) and show the
        # results label so the prompt text is never hidden behind it.
        graph = self._get_widget("widget_wpm_graph")
        if graph is not None:
            graph.setVisible(False)
        self.ui.label_text.setVisible(True)
        # Always center the quit prompt, regardless of caret alignment mode.
        self.ui.label_text.setAlignment(Qt.AlignCenter)
        self.ui.label_text.setText(self._quit_prompt_html(untyped_color, secondary))
        self._resize_to_fit()

    @staticmethod
    def _quit_prompt_html(untyped_color: str, secondary: str) -> str:
        """Return the rich-text quit prompt."""
        return (
            f'<span style="color:{untyped_color};">Quit TippyTappyTypes? </span>'
            f'<span style="color:{secondary}; font-weight:bold;">[y]</span>'
            f'<span style="color:{untyped_color};"> yes  </span>'
            f'<span style="color:{secondary}; font-weight:bold;">[n]</span>'
            f'<span style="color:{untyped_color};"> no</span>'
        )

    def _update_cursor_visibility(self) -> None:
        """Hide the mouse cursor while a typing test is actively in progress."""
        active = self.engine.start_time is not None and not self.showing_results
        if active:
            self.setCursor(Qt.BlankCursor)
        else:
            self.unsetCursor()

    def _show_results(self) -> None:
        self.showing_results = True
        self._update_cursor_visibility()
        wpm = self.engine.calculate_wpm()
        accuracy = self.engine.calculate_accuracy()
        duration = self.engine.get_duration()
        self._save_results(wpm, accuracy, duration)
        is_new_best, previous_pr, pr_key = self._record_personal_best(wpm, accuracy)
        self._render_results(wpm, accuracy, duration, is_new_best)
        self._prepare_graph(duration, wpm)
        if is_new_best:
            self._announce_personal_best(wpm, accuracy, previous_pr, pr_key)
        self.test_completed.emit({"wpm": wpm, "accuracy": accuracy,
                                  "duration": duration, "mistakes": self.engine.mistakes})

    def _save_results(self, wpm, accuracy, duration) -> None:
        """Persist the test and its n-gram deltas."""
        self.database.save_test(
            self.user_email, wpm, accuracy,
            self.engine.mistakes, duration
        )
        if self.engine.ngram_total:
            self.database.update_ngram_stats(
                self.user_email, self.engine.ngram_errors, self.engine.ngram_total
            )

    def _record_personal_best(self, wpm, accuracy):
        """Update the PR cache and database; return (is_new_best, previous, key)."""
        # A bucket with no stored best records the first result silently:
        # there is no record to beat yet, so nothing is announced or flashed.
        pr_key = self._pr_key()
        previous_pr = self._pr_cache.get(pr_key)
        is_new_best = previous_pr is not None and wpm > previous_pr
        if previous_pr is None or is_new_best:
            self._pr_cache[pr_key] = wpm
            self.database.save_personal_best(self.user_email, pr_key, wpm, accuracy)
        return is_new_best, previous_pr, pr_key

    def _render_results(self, wpm, accuracy, duration, is_new_best) -> None:
        """Show the results line, with a personal-best banner when beaten."""
        typed_color = self.config.get("typed_color", "#8b047e")
        best_line = ""
        if is_new_best:
            best_line = (
                f'<span style="color:{typed_color};font-weight:bold;">'
                f"New Personal Best: {wpm:.1f} WPM</span><br>"
            )
        self.ui.label_text.setText(
            f"{best_line}"
            f'<span style="color:{typed_color};">'
            f"WPM: {wpm:.1f}  |  Accuracy: {accuracy:.1f}%  |  "
            f"Time: {duration:.1f}s  |  SPACE: graph  |  TAB: restart"
            f"</span>"
        )

    def _prepare_graph(self, duration, wpm) -> None:
        """Load the samples into the graph and show the results label."""
        # Ensure the final WPM is captured in the samples for the graph.
        if not self.wpm_samples or self.wpm_samples[-1][0] < duration - 0.5:
            self.wpm_samples.append((duration, wpm))
        graph = self._get_widget("widget_wpm_graph")
        if graph is not None:
            primary = self.config.get("untyped_color", "#808080")
            typed_color = self.config.get("typed_color", "#8b047e")
            window_color = self.config.get("window_color", "#000000")
            graph.set_data(self.wpm_samples, primary, typed_color, window_color=window_color)
            graph.setVisible(False)
        self.ui.label_text.setVisible(True)
        self._show_graph = False
        self._resize_to_fit()

    def _announce_personal_best(self, wpm, accuracy, previous_pr, pr_key) -> None:
        """Flash and/or notify about a new personal best."""
        if self.config.get("flash_personal_best", True):
            self._start_pr_flash()
        if self.config.get("notify_personal_best", True):
            self.personal_best.emit({
                "wpm": wpm,
                "accuracy": accuracy,
                "previous_wpm": previous_pr,
                "pr_key": pr_key,
            })

    def _toggle_results_view(self) -> None:
        """Switch between the results label and the WPM graph (Space)."""
        if not self.showing_results:
            return
        graph = self._get_widget("widget_wpm_graph")
        if graph is None:
            return
        self._show_graph = not self._show_graph
        if self._show_graph:
            self.ui.label_text.setVisible(False)
            graph.setVisible(True)
            graph.update()
        else:
            graph.setVisible(False)
            self.ui.label_text.setVisible(True)
        self._resize_to_fit()

    def _set_hovering(self, hovering: bool) -> None:
        """Track mouse hover so the graph readout can react to it."""
        self._hovering = hovering

    # ------------------------------------------------------------------
    # Personal bests
    # ------------------------------------------------------------------

    def _pr_key(self) -> str:
        """Stable key identifying the personal-best bucket for the next test.

        Word and timed tests are bucketed by mode, option and word pool, so
        every pool keeps its own best. Quotes are bucketed by length only,
        because the quote itself is chosen at random.
        """
        if self.active_mode == MODE_QUOTES:
            return f"quotes:{QUOTE_OPTIONS[self.quote_index]}"
        if self.active_mode == MODE_TIME:
            return f"time:{TIME_OPTIONS[self.time_index]}:{self.current_test_name}"
        return f"words:{WORD_COUNT_OPTIONS[self.word_count_index]}:{self.current_test_name}"

    def _load_personal_bests(self) -> None:
        """Refresh the in-memory personal-best cache from the database.

        Merges by keeping the higher value per key instead of replacing the
        cache. Writes are queued on a background thread, so a read issued
        right after a test can still return the pre-test row; replacing the
        cache with that stale snapshot discards the best just recorded, and
        no later test can beat a value that is no longer there.
        """
        stored = self.database.get_personal_bests(self.user_email)
        for key, wpm in stored.items():
            current = self._pr_cache.get(key)
            if current is None or wpm > current:
                self._pr_cache[key] = wpm

    def _current_pr(self) -> Optional[float]:
        """Best WPM recorded for the current mode/option/pool, if any."""
        return self._pr_cache.get(self._pr_key())

    def _start_pr_flash(self) -> None:
        """Flash the window by inverting its colors a few times."""
        self._pr_flash_remaining = 6
        self._pr_flash_on = True
        self.pr_flash_timer.start()
        self.update()

    def _stop_pr_flash(self) -> None:
        """End the personal-best flash and restore the normal background."""
        self.pr_flash_timer.stop()
        self._pr_flash_remaining = 0
        if self._pr_flash_on:
            self._pr_flash_on = False
            self.update()

    def _on_pr_flash_tick(self) -> None:
        self._pr_flash_remaining -= 1
        if self._pr_flash_remaining <= 0:
            self._stop_pr_flash()
            return
        self._pr_flash_on = not self._pr_flash_on
        self.update()

    # ------------------------------------------------------------------
    # Hotkeys / input
    # ------------------------------------------------------------------

    def _key_matches(self, event: QKeyEvent, config_key: str, default: str) -> bool:
        configured: str = self.config.get(config_key, default)
        key_int = event.key() | int(event.modifiers().value)
        pressed = QKeySequence(key_int).toString()
        return pressed == QKeySequence(configured).toString()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.quit_prompt_active:
            self._handle_quit_prompt(event)
            return
        if self._handle_navigation(event):
            return
        if self._handle_hotkey(event):
            return
        self._handle_typing(event)

    def _handle_quit_prompt(self, event: QKeyEvent) -> None:
        """Handle y/n/Escape while the quit prompt is showing."""
        text = event.text().lower()
        if text == "y":
            QApplication.quit()
        elif text == "n" or event.key() == Qt.Key_Escape:
            self.quit_prompt_active = False
            self._restore_after_quit_prompt()

    def _restore_after_quit_prompt(self) -> None:
        """Restore the graph view if it was showing before the prompt."""
        if self.showing_results and self._show_graph:
            graph = self._get_widget("widget_wpm_graph")
            if graph is not None:
                self.ui.label_text.setVisible(False)
                graph.setVisible(True)
                self._resize_to_fit()
        else:
            self._update_display()

    def _handle_navigation(self, event: QKeyEvent) -> bool:
        """Handle Escape and Tab; return True when consumed."""
        if event.key() == Qt.Key_Escape:
            self._show_quit_prompt()
            return True
        if event.key() == Qt.Key_Tab:
            self._start_new_test()
            return True
        return False

    def _handle_hotkey(self, event: QKeyEvent) -> bool:
        """Handle every rebindable hotkey; return True when consumed."""
        if self._handle_opacity_hotkey(event):
            return True
        if self._handle_font_hotkey(event):
            return True
        if self._handle_align_hotkey(event):
            return True
        if self._handle_panel_hotkey(event):
            return True
        if self._handle_cycle_hotkey(event):
            return True
        return self._handle_theme_hotkey(event)

    def _handle_opacity_hotkey(self, event: QKeyEvent) -> bool:
        """Alt+Up / Alt+Down adjust opacity."""
        if self._key_matches(event, "hotkey_increase_opacity", "Alt+Up"):
            self._adjust_opacity(10)
            return True
        if self._key_matches(event, "hotkey_decrease_opacity", "Alt+Down"):
            self._adjust_opacity(-10)
            return True
        return False

    def _handle_font_hotkey(self, event: QKeyEvent) -> bool:
        """Ctrl+= / Ctrl+- adjust the typing font size."""
        if not event.modifiers() & Qt.ControlModifier:
            return False
        if event.key() == Qt.Key_Equal or event.key() == Qt.Key_Plus:
            self._adjust_font_size(1)
            return True
        if event.key() == Qt.Key_Minus:
            self._adjust_font_size(-1)
            return True
        return False

    def _handle_align_hotkey(self, event: QKeyEvent) -> bool:
        """Ctrl+Alt+Left / Ctrl+Alt+Right set the caret alignment."""
        if self._key_matches(event, "hotkey_align_left", "Ctrl+Alt+Left"):
            self._set_caret_alignment("left")
            return True
        if self._key_matches(event, "hotkey_align_center", "Ctrl+Alt+Right"):
            self._set_caret_alignment("center")
            return True
        return False

    def _handle_panel_hotkey(self, event: QKeyEvent) -> bool:
        """` toggles the details strip; / toggles the about panel."""
        if self._key_matches(event, "hotkey_toggle_stats", "`"):
            details = self._get_widget("widget_details")
            if details is not None:
                details.setVisible(not details.isVisible())
                self._resize_to_fit()
            return True
        if self._key_matches(event, "hotkey_toggle_about", "/"):
            self._toggle_about()
            return True
        return False

    def _handle_cycle_hotkey(self, event: QKeyEvent) -> bool:
        """Cycle the word pool, mode and option, before a test starts."""
        if self._key_matches(event, "hotkey_cycle_test_up", "Ctrl+Up"):
            self._cycle_active_test(-1)
            return True
        if self._key_matches(event, "hotkey_cycle_test_down", "Ctrl+Down"):
            self._cycle_active_test(1)
            return True
        if self._handle_mode_hotkey(event):
            return True
        return self._handle_option_hotkey(event)

    def _handle_mode_hotkey(self, event: QKeyEvent) -> bool:
        """Left / Right cycle the mode before a test starts."""
        if self._key_matches(event, "hotkey_cycle_mode_left", "Left"):
            if self.engine.start_time is None:
                self._cycle_active_mode(-1)
            return True
        if self._key_matches(event, "hotkey_cycle_mode_right", "Right"):
            if self.engine.start_time is None:
                self._cycle_active_mode(1)
            return True
        return False

    def _handle_option_hotkey(self, event: QKeyEvent) -> bool:
        """Up / Down cycle the option before a test starts."""
        if self._key_matches(event, "hotkey_cycle_option_up", "Up"):
            if self.engine.start_time is None:
                self._cycle_mode_option(self.active_mode, -1)
            return True
        if self._key_matches(event, "hotkey_cycle_option_down", "Down"):
            if self.engine.start_time is None:
                self._cycle_mode_option(self.active_mode, 1)
            return True
        return False

    def _handle_theme_hotkey(self, event: QKeyEvent) -> bool:
        """Alt+Left / Alt+Right cycle color themes."""
        if event.key() == Qt.Key_Left and event.modifiers() & Qt.AltModifier:
            self._cycle_theme(-1)
            return True
        if event.key() == Qt.Key_Right and event.modifiers() & Qt.AltModifier:
            self._cycle_theme(1)
            return True
        return False

    def _handle_typing(self, event: QKeyEvent) -> None:
        """Handle Space on results, Backspace, and printable characters."""
        if self.showing_results:
            if event.key() == Qt.Key_Space:
                self._toggle_results_view()
            return
        if event.key() == Qt.Key_Backspace:
            self._handle_backspace(event)
            return
        text = event.text()
        if len(text) == 1 and text.isprintable():
            self._handle_char(text)

    def _handle_backspace(self, event: QKeyEvent) -> None:
        """Delete a character or word and re-anchor the display."""
        if self.paused:
            return
        if event.modifiers() & Qt.ControlModifier:
            self.engine.backspace_word()
        else:
            self.engine.backspace()
        if self.config.get("move_per_word", False):
            # Re-anchor to the word containing the caret so the display
            # steps word-by-word when backspacing.
            self.display_word_start = self._word_start_at(self.engine.position - 1)
        self._update_display()

    def _handle_char(self, text: str) -> None:
        """Process one printable character and advance the test."""
        self.last_keypress_time = time_module.time()
        if self.paused:
            return
        is_correct, complete = self.engine.process_char(text)
        expected = self.engine.text[self.engine.position - 1]
        self.database.update_char_stats(self.user_email, expected, not is_correct)
        self._advance_status_anim()
        self._anchor_word_start()
        if complete:
            self._finish_test()
        else:
            self._continue_test()

    def _anchor_word_start(self) -> None:
        """Anchor the display on the word being typed when move_per_word is on."""
        if self.config.get("move_per_word", False):
            # The trailing space belongs to the completed word, so the view
            # only advances when the next word's first character is typed.
            self.display_word_start = self._word_start_at(self.engine.position - 1)

    def _finish_test(self) -> None:
        """Handle the last character of a test."""
        if self.active_mode == MODE_TIME:
            self._extend_timed_buffer()
            self._update_display()
        else:
            self._show_results()

    def _continue_test(self) -> None:
        """Handle a character in the middle of a test."""
        if self.active_mode == MODE_TIME:
            self._check_timed_buffer()
        self._update_display()
        self._update_cursor_visibility()

    def _adjust_opacity(self, delta: int) -> None:
        current = self.config.get("bg_opacity", 128)
        new_val = max(0, min(255, current + delta))
        self.config.set("bg_opacity", new_val)
        self.config.save()
        self.update()

    def _adjust_font_size(self, delta: int) -> None:
        """Increase/decrease the typing font size and persist it to config."""
        current = int(self.config.get("font_size", 24))
        new_val = max(5, min(72, current + delta))
        self.config.set("font_size", new_val)
        self.config.save()
        self._apply_config()
        self._resize_to_fit()
        self._set_status(f"Font size: {new_val}")

    def _set_caret_alignment(self, mode: str) -> None:
        """Set caret alignment mode (left/center) and persist it to config."""
        mode = "left" if mode == "left" else "center"
        self.config.set("text_align", mode)
        self.config.save()
        self._apply_config()
        self._update_display()
        self._set_status(f"Caret: {'Left' if mode == 'left' else 'Center'} aligned")

    # ------------------------------------------------------------------
    # Status / pause
    # ------------------------------------------------------------------

    def _check_status(self) -> None:
        if self._status_should_skip():
            return
        new_status = self._classify_status()
        self._apply_pause(new_status)
        self._set_status(new_status)

    def _status_should_skip(self) -> bool:
        """Return True when the status label must be left alone this tick."""
        # Don't clobber the transient theme-name banner in label_status.
        if self._theme_banner_showing:
            return True
        # While a quote test is active, show the quote's author as credit.
        if self.active_mode == MODE_QUOTES and self.current_quote_author:
            self._show_quote_credit()
            return True
        # Never started or already showing results — clear only if not in a
        # paused-but-was-running state (so status persists while paused)
        if self.showing_results:
            self._set_status("")
            return True
        if self.engine.start_time is None and not self.paused:
            self._set_status("")
            return True
        return False

    def _classify_status(self) -> str:
        """Return the status implied by focus, key recency and pause state."""
        if not self.isActiveWindow():
            return STATUS_UNFOCUSED
        if time_module.time() - self.last_keypress_time > 5.0:
            return STATUS_UNRESPONSIVE
        if self.paused:
            return STATUS_STOPPED
        return STATUS_TYPING

    def _apply_pause(self, new_status: str) -> None:
        """Pause or resume the clock to match the classified status."""
        should_pause = new_status in (STATUS_UNFOCUSED, STATUS_UNRESPONSIVE)
        if should_pause and not self.paused:
            self._pause_clock()
        elif not should_pause and self.paused and new_status == STATUS_TYPING:
            self._resume_clock()

    def _pause_clock(self) -> None:
        """Stop the clock and accumulate the elapsed time."""
        self.paused = True
        if self.engine.start_time is not None:
            self.paused_elapsed += time_module.time() - self.engine.start_time
            self.engine.start_time = None

    def _resume_clock(self) -> None:
        """Restart the clock from the accumulated paused time."""
        self.paused = False
        self.engine.start_time = time_module.time() - self.paused_elapsed

    def _show_quote_credit(self) -> None:
        """Show the current quote's author in the status label."""
        color = self.config.get("typed_color", "#8b047e")
        self.ui.label_status.setText(
            f'<span style="color:{color};font-size:9px;">— {self.current_quote_author}</span>'
        )
        # Let the user hover to see the full author if it gets cut off.
        self.ui.label_status.setToolTip(self.current_quote_author)

    def _load_status_frames(self) -> None:
        """Load the typing animation PNGs from resources/anims/status."""
        base = resource_path("resources/anims/status")
        for i in range(1, 5):
            path = os.path.join(base, f"typing_{i:02d}.PNG")
            if not os.path.exists(path):
                print(f"WARNING: status frame not found: {path}")
                continue
            pix = QPixmap(path)
            if pix.isNull():
                print(f"WARNING: status frame failed to load: {path}")
                continue
            self._status_frames.append(pix)

    def _advance_status_anim(self) -> None:
        """Advance to the next typing frame (called on each character typed)."""
        if not self._status_frames:
            return
        self._status_anim_index = (self._status_anim_index + 1) % len(self._status_frames)
        character = getattr(self, "character", None)
        if character is not None:
            character.advance()

    def _set_status(self, status: str) -> None:
        self.status_text = status
        character = getattr(self, "character", None)
        if character is not None:
            character.set_active(status == STATUS_TYPING)
        if status in (STATUS_TYPING, STATUS_STOPPED, STATUS_UNFOCUSED,
                      STATUS_UNRESPONSIVE, ""):
            return
        self._show_transient_status(status)

    def _show_transient_status(self, status: str) -> None:
        """Show a transient text message (e.g. "Font size: 24")."""
        self.status_anim_frame = (self.status_anim_frame + 1) % 4
        dots = "." * self.status_anim_frame
        self.ui.label_status.setText(
            f'<span style="color:#aaaaaa;font-size:9px;">{status}{dots}</span>'
        )
        self._resize_to_fit()

    # ------------------------------------------------------------------
    # Stats display
    # ------------------------------------------------------------------

    def _update_stats_display(self) -> None:
        if self.showing_results:
            return
        if self.engine.start_time is None and not self.paused:
            text = self._idle_stats_text()
        else:
            text = self._running_stats_text()
            if text is None:
                return
        typed_color = self.config.get("typed_color", "#8b047e")
        self.ui.label_stats.setText(
            f'<span style="color:{typed_color};">{text}</span>'
        )

    def _idle_stats_text(self) -> str:
        """Return the stats line shown before a test starts."""
        stats = self.database.get_stats(self.user_email)
        pr = self._current_pr()
        pr_text = f"{pr:.1f}" if pr is not None else "--"
        return (
            f"Test: {self.current_test_name}  |  "
            f"PR: {pr_text}  |  "
            f"Avg WPM: {stats.get('avg_wpm', 0.0):.1f}  |  "
            f"Avg Accuracy: {stats.get('avg_accuracy', 0.0):.1f}%"
        )

    def _running_stats_text(self) -> Optional[str]:
        """Return the live stats line, or None when the test just ended."""
        elapsed = self._elapsed_seconds()
        time_display = self._time_display(elapsed)
        if time_display is None:
            return None
        current_wpm = self._current_wpm(elapsed)
        self._sample_wpm(elapsed, current_wpm)
        return (
            f"WPM: {current_wpm:.1f}  |  "
            f"Accuracy: {self.engine.calculate_accuracy():.1f}%  |  "
            f"{time_display}"
        )

    def _elapsed_seconds(self) -> float:
        """Return the elapsed test time, or the paused total."""
        if self.engine.start_time is not None:
            return time_module.time() - self.engine.start_time
        return self.paused_elapsed

    def _time_display(self, elapsed: float) -> Optional[str]:
        """Return the time label, or None when a timed test has expired."""
        if self.active_mode != MODE_TIME or self.paused:
            return f"Time: {elapsed:.1f}s"
        time_limit = TIME_OPTIONS[self.time_index]
        if elapsed >= time_limit:
            self.engine.end_time = self.engine.start_time + time_limit
            self._show_results()
            return None
        return f"Time: {time_limit - elapsed:.1f}s left"

    def _current_wpm(self, elapsed: float) -> float:
        """Return the cumulative WPM for the elapsed time."""
        if elapsed <= 0:
            return 0.0
        return (self.engine.total_chars / 5.0) / (elapsed / 60.0)

    def _sample_wpm(self, elapsed: float, current_wpm: float) -> None:
        """Record a WPM sample once per interval while the test runs."""
        # Skip the first few seconds so the opening point isn't inflated by
        # the tiny-time-window effect of cumulative WPM.
        if self.engine.start_time is None or self.paused:
            return
        if elapsed < WPM_FIRST_SAMPLE_AT:
            return
        if self.wpm_samples and elapsed - self.wpm_samples[-1][0] < WPM_SAMPLE_INTERVAL:
            return
        self.wpm_samples.append((elapsed, current_wpm))

    # ------------------------------------------------------------------
    # Paint / drag
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        bg_opacity = self.config.get("bg_opacity", 128)
        window_color = self.config.get("window_color", "#000000")
        from PySide6.QtGui import QColor
        base = QColor(window_color)
        if self._pr_flash_on:
            # Personal-best flash: invert the window color at full opacity.
            base = QColor(255 - base.red(), 255 - base.green(), 255 - base.blue())
            base.setAlpha(255)
        else:
            base.setAlpha(bg_opacity)
        painter.fillRect(self.rect(), base)

    def enterEvent(self, event) -> None:
        self._set_hovering(True)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._set_hovering(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.modifiers(): # if event.modifiers() & Qt.AltModifier:
            self.dragging = True
            self.drag_start_pos = event.globalPosition().toPoint() - self.pos()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self.dragging and event.modifiers(): # if self.dragging and event.modifiers() & Qt.AltModifier:
            self.move(event.globalPosition().toPoint() - self.drag_start_pos)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self.dragging:
            self.dragging = False
            self.drag_start_pos = None
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:
        if self.engine.start_time is None or self.showing_results:
            delta = event.angleDelta().y()
            direction = -1 if delta > 0 else 1
            self._cycle_mode_option(self.active_mode, direction)
        else:
            super().wheelEvent(event)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def _render_update_icon(self, color: str) -> None:
        """Render the apps-16 Octicon SVG into label_update with the given fill color.

        label_update holds a pixmap, so a stylesheet color cannot recolor it —
        the fill color must be baked into the SVG at render time.
        """
        from PySide6.QtSvg import QSvgRenderer
        from PySide6.QtCore import QByteArray
        renderer = QSvgRenderer(QByteArray(self._update_icon_svg(color).encode()))
        pixmap = QPixmap(16, 16)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()
        self.ui.label_update.setPixmap(pixmap)

    @staticmethod
    def _update_icon_svg(color: str) -> str:
        """Return the apps-16 Octicon SVG with the fill color baked in."""
        return (
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="16" height="16">'
            f'<path fill="{color}" d="M9.5 3.25a2.25 2.25 0 1 1 3 2.122V6A2.5 2.5 0 0 1 10 8.5H6a1 1 0 0 0-1 1v1.128a2.251 2.251 0 1 1-1.5 0V5.372a2.25 2.25 0 1 1 1.5 0v1.836A2.493 2.493 0 0 1 6 7h4a1 1 0 0 0 1-1v-.628A2.25 2.25 0 0 1 9.5 3.25Zm-6 0a.75.75 0 1 0 1.5 0 .75.75 0 0 0-1.5 0Zm8.25-.75a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5ZM4.25 12a.75.75 0 1 0 0 1.5.75.75 0 0 0 0-1.5Z"/>'
            f'</svg>'
        )

    def show_update_badge(self, latest_version: str) -> None:
        """Render the apps-16 Octicon SVG into label_update and make it visible."""
        secondary = self.config.get("typed_color", "#8b047e")
        self._render_update_icon(secondary)
        self.ui.label_update.setToolTip(f"TippyTappyTypes {latest_version} is available — click to update")
        self.ui.label_update.setVisible(True)

        # Make the version label clickable to update too (1.d)
        self._pending_update_version = latest_version
        self._update_version_label()
        # Clicks on label_update / label_version are handled in ChildEventFilter,
        # so the version label must not reset its handler afterwards.
        self._resize_to_fit()


    def set_update_url(self, url: str) -> None:
        self._pending_update_url = url

    def _on_update_clicked(self) -> None:
        if not self._pending_update_url:
            return
        from PySide6.QtWidgets import QMessageBox
        reply = QMessageBox.question(
            self,
            "Update Available",
            f"A new version of TippyTappyTypes is available.\n\nDownload and install now?\n"
            f"The app will restart automatically.",
            QMessageBox.Yes | QMessageBox.No,
        )
        if reply == QMessageBox.Yes:
            self.update_requested.emit()

    def update_user(self, user_email: Optional[str]) -> None:
        changed = user_email != self.user_email
        self.user_email = user_email
        self._load_problem_chars()
        self._load_problem_ngrams()
        # Only re-read personal bests when the account actually changed. This
        # is also called after every completed test, and reloading there would
        # race the queued write and drop the best just recorded.
        if changed:
            self._load_personal_bests()

    def apply_config(self) -> None:
        self._apply_config()
        self._update_position()
        self._update_display()
        self._update_mode_labels()
        self._install_child_filter()
        character = getattr(self, "character", None)
        if character is not None:
            character.apply_theme()
            character.align_to(self.geometry())