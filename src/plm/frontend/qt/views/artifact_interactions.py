"""Artifact drawer behavior extracted from its widget construction."""

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from PyQt5 import QtCore, QtGui, QtWidgets


def editor_command(editor):
    """Split the configured editor into an executable and its arguments.

    A value that names an existing file is taken whole, so a path with
    spaces needs no quoting; otherwise it is a command line such as
    ``code -g`` or ``gvim --remote-tab``.
    """
    editor = (editor or "").strip()
    whole = Path(editor).expanduser()
    if editor and whole.is_file():
        return [str(whole)]
    try:
        parts = [part.strip('"') for part in shlex.split(editor, posix=os.name != "nt")]
    except ValueError:
        parts = []
    if parts:
        candidate = Path(parts[0]).expanduser()
        executable = str(candidate) if candidate.is_file() else shutil.which(parts[0])
        if executable is not None:
            return [executable, *parts[1:]]
    raise OSError(f"未找到 {editor}，请在设置中配置编辑器。")


class ArtifactInteractions:
    """Focused artifact drawer behavior; widgets are owned by ArtifactsPanel."""

    def show_search(self):
        if self._readable and self.svg_preview.isHidden():
            self.search_bar.show()
            self.search_input.setFocus()
            self.search_input.selectAll()

    def hide_search(self):
        self.search_bar.hide()
        (self.preview if self.svg_preview.isHidden() else self.svg_preview).setFocus()

    def _handle_escape(self):
        if self.file_popup.isVisible():
            self.file_popup.hide()
        else:
            self.hide_search()

    def _search_changed(self, *_):
        self.preview.moveCursor(QtGui.QTextCursor.Start)
        self.find_text()

    def find_text(self, backwards=False):
        query = self.search_input.text()
        if not query or not self._readable:
            self.search_status.clear()
            return False
        if query.startswith(":"):
            value = query[1:].strip()
            if not value.isdigit() or int(value) < 1:
                self.search_status.setText("无效行号")
                return False
            line = int(value)
            block = self.preview.document().findBlockByNumber(line - 1)
            if not block.isValid():
                self.search_status.setText("行号超出范围")
                return False
            self.preview.setTextCursor(QtGui.QTextCursor(block))
            self.preview.centerCursor()
            self.search_status.setText(f"第 {line} 行")
            return True
        flags = QtGui.QTextDocument.FindBackward if backwards else QtGui.QTextDocument.FindFlags()
        found = self.preview.find(query, flags)
        if not found:
            self.preview.moveCursor(QtGui.QTextCursor.End if backwards else QtGui.QTextCursor.Start)
            found = self.preview.find(query, flags)
        self.search_status.setText("" if found else "未找到")
        return found

    def _set_tree_visible(self, visible):
        if visible and self.selection.files:
            self.file_popup.show_below(self.path_button)
        else:
            self.file_popup.hide()

    def _on_tree_popup_dismissed(self):
        self.path_button.blockSignals(True)
        self.path_button.setChecked(False)
        self.path_button.blockSignals(False)

    def _apply_toolbar_density(self, width):
        # File selection and maximize stay reachable; other actions overflow.
        width = int(width)
        self.refresh_button.setVisible(width >= 280)
        self.open_editor_button.setVisible(width >= 360)
        self.search_button.setVisible(width >= 360)
        self.copy_path_button.setVisible(width >= 410)
        self.diff_button.setVisible(width >= 460)
        self.path_button.show()
        self.maximize_button.show()
        self.close_button.show()
        self._sync_overflow_menu()

    def _sync_overflow_menu(self):
        has_overflow = False
        for action, button in self._overflow_actions:
            hidden = button.isHidden()
            action.setVisible(hidden)
            action.setEnabled(button.isEnabled())
            if action.isCheckable():
                action.setChecked(button.isChecked())
            has_overflow |= hidden
        self.more_button.setVisible(has_overflow)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_toolbar_density(event.size().width())
        if hasattr(self, "file_popup"):
            self.file_popup.hide()

    def hideEvent(self, event):
        if hasattr(self, "file_popup"):
            self.file_popup.hide()
        super().hideEvent(event)

    def set_maximized(self, maximized: bool):
        self.is_maximized = bool(maximized)
        if self.is_maximized:
            self._resize_origin_x = None
            self._resize_origin_width = None
            self.unsetCursor()

    def mousePressEvent(self, event):
        if (
            not self.is_maximized
            and event.button() == QtCore.Qt.LeftButton
            and event.pos().x() <= self.RESIZE_EDGE_WIDTH
        ):
            self._resize_origin_x = event.globalPos().x()
            self._resize_origin_width = self.width()
            self.setCursor(QtCore.Qt.SplitHCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (
            not self.is_maximized
            and self._resize_origin_x is not None
            and event.buttons() & QtCore.Qt.LeftButton
        ):
            delta = self._resize_origin_x - event.globalPos().x()
            self.widthRequested.emit(self._resize_origin_width + delta)
            event.accept()
            return
        if not self.is_maximized and event.pos().x() <= self.RESIZE_EDGE_WIDTH:
            self.setCursor(QtCore.Qt.SplitHCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._resize_origin_x is not None:
            self._resize_origin_x = None
            self._resize_origin_width = None
            if event.pos().x() > self.RESIZE_EDGE_WIDTH:
                self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if self._resize_origin_x is None:
            self.unsetCursor()
        super().leaveEvent(event)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.MouseButtonPress and self.file_tree.isVisible():
            if watched is self.preview.viewport():
                self.path_button.setChecked(False)
            elif watched is self.file_tree.viewport() and self.file_tree.itemAt(event.pos()) is None:
                self.path_button.setChecked(False)
        return super().eventFilter(watched, event)

    def copy_path(self):
        if self.current_path is not None:
            QtWidgets.QApplication.clipboard().setText(str(self.current_path))

    def open_in_editor(self):
        if self.current_path is None:
            return
        path = self.current_path
        editor = self.editor_path_provider()

        def launch(_progress):
            if not path.is_file():
                raise OSError("文件已不存在，请刷新文件列表。")
            subprocess.Popen([*editor_command(editor), str(path)])

        self.tasks.submit(launch, lambda _result: None,
                          lambda error: QtWidgets.QMessageBox.warning(self, "无法打开编辑器", str(error)))
