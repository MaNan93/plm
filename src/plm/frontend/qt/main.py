#!/usr/bin/env python3
"""
plm -gui -- PIPE Lane Mapper config editor and generator.

Run: python run.py -gui
(or, once installed: plm -gui)
"""

import argparse
import sys
from pathlib import Path


# Exposed at module scope so callers/tests can patch ``QtWidgets`` and
# ``MainWindow`` before invoking ``main``, while keeping ``--help`` free of
# any PyQt5 import. APP_ICON_PATH is a plain path and never needs Qt.
APP_ICON_PATH = Path(__file__).resolve().parent / "assets" / "app_icon.svg"


def _load_qt_modules():
    """Import (once) the Qt modules this entry point drives, without overwriting
    a ``MainWindow`` a caller may already have patched onto the module."""
    if "QtCore" not in globals():
        try:
            from PyQt5 import QtCore, QtGui, QtWidgets
        except ImportError:
            sys.exit(
                "plm -gui needs PyQt5. Install it with:\n"
                '    pip install "plm[qt]"\n'
                "(or, offline, transfer the PyQt5/PyQt5-sip wheels to this machine and pip install those)."
            )
        globals().update(QtCore=QtCore, QtGui=QtGui, QtWidgets=QtWidgets)
    return globals()["QtCore"], globals()["QtGui"], globals()["QtWidgets"]


def _load_main_window():
    if "MainWindow" not in globals():
        from plm.frontend.qt.main_window import MainWindow
        globals()["MainWindow"] = MainWindow
    return globals()["MainWindow"]


def __getattr__(name):
    if name in ("QtCore", "QtGui", "QtWidgets"):
        _load_qt_modules()
        return globals()[name]
    if name == "MainWindow":
        _load_qt_modules()
        _load_main_window()
        return globals()["MainWindow"]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = argparse.ArgumentParser(
        prog='plm-gui',
        description='Qt editor and generator for PIPE Lane Mapper workspaces.',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
        epilog=(
            'Run from the plm repository (Python 3.12 recommended):\n'
            '  uv run plm-gui\n'
            '  uv run plm-gui --help\n'
            '  uv run python run.py -gui\n'
            'Command-line generation: uv run plm generate --help'
        ),
    )
    # Keep Qt-specific arguments intact; help exits before importing Qt.
    parser.parse_known_args(argv)

    QtCore, QtGui, QtWidgets = _load_qt_modules()
    MainWindow = _load_main_window()

    if hasattr(QtCore.Qt, "AA_EnableHighDpiScaling"):
        QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_EnableHighDpiScaling, True)
    if hasattr(QtCore.Qt, "AA_UseHighDpiPixmaps"):
        QtWidgets.QApplication.setAttribute(QtCore.Qt.AA_UseHighDpiPixmaps, True)
    app = QtWidgets.QApplication([sys.argv[0], *argv])
    app.setApplicationName("plmConsultant")
    if APP_ICON_PATH.is_file():
        # Set on the app, not just the main window, so every top-level
        # window/dialog (Settings, Documentation, ...) that doesn't set
        # its own icon inherits this one for free.
        app.setWindowIcon(QtGui.QIcon(str(APP_ICON_PATH)))
    # Custom QSS on QTabBar/QPushButton/etc. renders inconsistently (tabs
    # overlapping, buttons losing their box) under whichever native style
    # (windowsvista, GTK, ...) is active by default -- each native style
    # bakes in its own tab-overlap/button-chrome metrics that generic QSS
    # doesn't fully override. Fusion is Qt's own style, built to be styled,
    # so switching to it before applying the stylesheet is what makes the
    # QSS below render the way it's written rather than fighting the
    # platform style underneath it.
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    try:
        return app.exec_()
    finally:
        # Keep QApplication and the window alive until Python worker code has
        # finished, before the interpreter begins tearing down Qt objects.
        QtCore.QThreadPool.globalInstance().waitForDone()


if __name__ == "__main__":
    sys.exit(main())
