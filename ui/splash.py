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
import time
from pathlib import Path

from PySide6 import QtWidgets, QtGui
from PySide6.QtCore import (
    Qt,
    QTimer,
    QCoreApplication, Signal
)
from PySide6.QtGui import (
    QFont,
    QPixmap,
    QColor, QMouseEvent,

)
from PySide6.QtWidgets import (
    QLabel,
    QSplashScreen,
    QVBoxLayout,
    QWidget, QDialog, QMainWindow,
)
from project_info import Info, resource_path
from ui.generated.splash_screen import Ui_splash_screen


class SplashScreen(QDialog, Ui_splash_screen):
    signal_splash_screen_closed = Signal()

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.setupUi(self)
        self._build_splash()
        self._fill_labels()
        self._show_and_wait()

    def _build_splash(self) -> None:
        """Create the QSplashScreen and load its pixmap."""
        self.splash_screen = QSplashScreen()
        splash_path = resource_path(Info.SPLASH_PATH)
        pixmap = QPixmap(splash_path)
        if pixmap.isNull():
            print(f"WARNING: splash image not found or unsupported: {splash_path}")
        self.splash_screen.setPixmap(pixmap.scaledToWidth(200, Qt.SmoothTransformation))
        self.splash_screen.setWindowFlags(
            Qt.SplashScreen | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        )

    def _fill_labels(self) -> None:
        """Fill the footer and title labels and attach the layout."""
        self.label_footer.setText(f'{Info.COPYRIGHT}\n'
                                  f'{Info.NOTICE}')
        self.label_tool_title.setText(Info.PROJECT_TITLE)
        layout = QVBoxLayout()
        layout.addWidget(self.topLevelWidget())
        self.splash_screen.setLayout(layout)

    def _show_and_wait(self) -> None:
        """Show the splash for one second, then close both windows."""
        self.splash_screen.show()
        QCoreApplication.processEvents()
        time.sleep(1)
        self.signal_splash_screen_closed.emit()
        self.splash_screen.close()
        self.close()

    def mousePressEvent(self, mouse_event: QMouseEvent) -> None:
        self.splash_screen.close()
        self.close()

    def close(self) -> None:
        super().close()
        self.signal_splash_screen_closed.emit()