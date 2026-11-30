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


from typing import Optional
import ctypes
import os
import subprocess
import sys
from PySide6.QtWidgets import (
    QApplication, QSystemTrayIcon, QMenu
)
from PySide6.QtGui import QIcon, QAction, QKeySequence
from PySide6.QtCore import QObject, Signal, QEvent, Qt

from project_info import Info, resource_path
from src.config import Config
from src.database import Database
from src.auth import GoogleAuth
from src.typing_overlay import TypingOverlay
from src.settings_window import SettingsWindow
from src.updater import Updater
from ui.splash import SplashScreen


class TippyTappyTypesApp(QObject):
    """Main application controller."""

    def __init__(self) -> None:
        """Initialize TippyTappyTypes application."""
        super().__init__()
        self.app: QApplication = QApplication(sys.argv)
        self.app.setQuitOnLastWindowClosed(False)
        self._create_components()
        self._setup_tray()
        self._connect_signals()
        self.app.installEventFilter(self)
        if self.auth.is_logged_in():
            self.auth.login()
        self.splash: SplashScreen = SplashScreen()
        self.updater.check_async()

    def _create_components(self) -> None:
        """Build the config, database, auth, settings and updater objects."""
        self.config: Config = Config()
        self.database: Database = Database()
        self.auth: GoogleAuth = GoogleAuth()
        self.overlay: Optional[TypingOverlay] = None
        self.settings_window: SettingsWindow = SettingsWindow(
            self.config, self.database, self.auth
        )
        self.updater: Updater = Updater(Info.GITHUB_REPO, Info.VERSION)

    def _setup_tray(self) -> None:
        """Setup system tray icon and menu."""
        self.tray_icon: QSystemTrayIcon = QSystemTrayIcon(self.app)
        self.tray_icon.setIcon(self._create_icon())
        self.tray_icon.setContextMenu(self._build_tray_menu())
        self.tray_icon.activated.connect(self._tray_activated)
        self.tray_icon.show()
        self._show_typing_overlay()

    def _build_tray_menu(self) -> QMenu:
        """Build the tray context menu."""
        tray_menu: QMenu = QMenu()
        self._add_action(tray_menu, "Start Typing Test", self._show_typing_overlay)
        self._add_action(tray_menu, "Toggle Typing Window", self._toggle_typing_overlay)
        self._add_action(tray_menu, "Settings", self._show_settings)
        tray_menu.addSeparator()
        self._add_action(tray_menu, "Quit", self._quit_app)
        return tray_menu

    def _add_action(self, menu: QMenu, label: str, slot) -> None:
        """Add a labelled action to a menu and connect it to a slot."""
        action: QAction = QAction(label, self.app)
        action.triggered.connect(slot)
        menu.addAction(action)
    
    def _create_icon(self) -> QIcon:
        """
        Create application icon.
        
        Returns:
            QIcon for system tray
        """
        import os
        favicon_path = resource_path('resources/favicon.PNG')
        if os.path.exists(favicon_path):
            return QIcon(favicon_path)
        
        from PySide6.QtGui import QPixmap, QPainter
        pixmap: QPixmap = QPixmap(64, 64)
        pixmap.fill(Qt.transparent)
        painter: QPainter = QPainter(pixmap)
        painter.setBrush(Qt.white)
        painter.drawEllipse(8, 8, 48, 48)
        painter.end()
        return QIcon(pixmap)
    
    def _connect_signals(self) -> None:
        """Connect signals between components."""
        self.settings_window.start_typing_test.connect(
            self._show_typing_overlay
        )
        self.settings_window.settings_changed.connect(
            self._handle_settings_changed
        )
        self.updater.update_available.connect(self._handle_update_available)
    
    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        """
        Filter global keyboard events.
        
        Args:
            obj: Object receiving the event
            event: Event to filter
            
        Returns:
            True if event handled, False otherwise
        """
        if event.type() == QEvent.KeyPress:
            if (event.key() == Qt.Key_Comma and 
                event.modifiers() == Qt.ControlModifier):
                self._show_settings()
                return True
        return super().eventFilter(obj, event)
    
    def _tray_activated(self, reason) -> None:
        """
        Handle system tray icon activation.
        
        Args:
            reason: Activation reason
        """
        if reason == QSystemTrayIcon.DoubleClick:
            self._show_typing_overlay()
    
    def _show_typing_overlay(self) -> None:
        """Show or create typing overlay."""
        if self.overlay is None:
            self._create_overlay()
        self.overlay.show()
        self.overlay.activateWindow()
        self.overlay.setFocus()

    def _create_overlay(self) -> None:
        """Build the overlay and connect its signals."""
        user_email: Optional[str] = self.auth.user_email
        self.overlay = TypingOverlay(self.config, self.database, user_email)
        self.overlay.test_completed.connect(self._handle_test_completed)
        self.overlay.personal_best.connect(self._handle_personal_best)
        self.overlay.settings_requested.connect(self._show_settings)
        self.overlay.quit_requested.connect(self._quit_app)
    
    def _toggle_typing_overlay(self) -> None:
        """Show or hide the typing overlay from the tray menu.

        Creates the overlay first if it does not exist yet, so this works as a
        fallback when the character window cannot be clicked.
        """
        if self.overlay is None:
            self._show_typing_overlay()
            return
        self.overlay.toggle_visibility()

    def _show_settings(self) -> None:
        """Show settings window."""
        self.settings_window.show()
        self.settings_window.activateWindow()
    
    def _handle_settings_changed(self) -> None:
        """Handle settings change event."""
        if self.overlay:
            self.overlay.apply_config()
    
    def _handle_test_completed(self, results: dict) -> None:
        """
        Handle typing test completion.
        
        Args:
            results: Test results dictionary
        """
        if self.overlay:
            self.overlay.update_user(self.auth.user_email)
    
    def _handle_personal_best(self, results: dict) -> None:
        """
        Show a system notification for a new personal best.

        Args:
            results: Personal best details (wpm, accuracy, previous_wpm, pr_key)
        """
        if not self.tray_icon.isSystemTrayAvailable():
            return
        wpm = results.get("wpm", 0.0)
        accuracy = results.get("accuracy", 0.0)
        previous = results.get("previous_wpm")
        body = f"{wpm:.1f} WPM at {accuracy:.1f}% accuracy"
        if previous is not None:
            body += f", up from {previous:.1f} WPM"
        self.tray_icon.showMessage(
            "New Personal Best",
            body,
            QSystemTrayIcon.MessageIcon.Information,
            5000,
        )

    def _handle_update_available(self, latest_version: str, download_url: str) -> None:
        """Show update badge on overlay when a new release is found."""
        if self.overlay:
            self.overlay.set_update_url(download_url)
            self.overlay.show_update_badge(latest_version)
            self.overlay.update_requested.connect(
                lambda: self._do_update(download_url)
            )

    def _do_update(self, download_url: str) -> None:
        """Download the new installer and relaunch."""
        if not download_url:
            return
        self.updater.download_finished.connect(self._launch_installer)
        self.updater.download_and_install_async(download_url)

    def _launch_installer(self, path: str) -> None:
        self.updater.launch_installer()
        self._quit_app()

    def _quit_app(self) -> None:
        """Quit the application."""
        if self.overlay:
            self.overlay.close()
        self.settings_window.close()
        self.tray_icon.hide()
        self.database.close()
        self.app.quit()
    
    def run(self) -> int:
        """
        Run the application.
        
        Returns:
            Application exit code
        """
        return self.app.exec()


def _relaunch_unelevated_if_needed() -> None:
    """If we're running elevated, relaunch unelevated via explorer.exe.

    An elevated TippyTappyTypes cannot receive keys injected by unelevated
    remappers (PowerToys Keyboard Manager, AutoHotkey, etc.) due to UIPI.
    This is most common after an NSIS install where the installer runs
    elevated and launches the app from the Finish page.
    """
    if not _should_relaunch_unelevated():
        return
    exe_path = sys.executable
    explorer = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "explorer.exe")
    subprocess.Popen([explorer, exe_path])
    sys.exit(0)


def _should_relaunch_unelevated() -> bool:
    """True when running elevated from a packaged exe."""
    if not ctypes.windll.shell32.IsUserAnAdmin():
        return False
    # PyInstaller one-dir build: sys.executable is TippyTappyTypes.exe.
    # Dev mode: python.exe — do not relaunch (would recurse via venv python).
    return os.path.basename(sys.executable).lower() != "python.exe"


def main() -> None:
    """Application entry point."""
    _relaunch_unelevated_if_needed()
    app: TippyTappyTypesApp = TippyTappyTypesApp()
    sys.exit(app.run())


if __name__ == "__main__":
    main()
