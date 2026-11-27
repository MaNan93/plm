"""Native vector preview for generated clock diagrams."""

from PyQt5 import QtCore, QtGui, QtSvg, QtWidgets


class SvgPreview(QtWidgets.QGraphicsView):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setScene(QtWidgets.QGraphicsScene(self))
        self.renderer = QtSvg.QSvgRenderer(self)
        self.setRenderHint(QtGui.QPainter.Antialiasing)
        self.setBackgroundBrush(QtGui.QColor('#FFFFFF'))
        self.setDragMode(self.ScrollHandDrag)
        self.setTransformationAnchor(self.AnchorUnderMouse)
        self.setToolTip('滚轮缩放 · 拖动平移 · 双击适应窗口 · 右键导出 PNG')
        self._svg_text = ''
        self._fit_timer = QtCore.QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self.fit_diagram)

    def load_svg(self, text):
        self.scene().clear()
        if not self.renderer.load(QtCore.QByteArray(text.encode('utf-8'))):
            self._svg_text = ''
            return False
        self._svg_text = text
        item = QtSvg.QGraphicsSvgItem()
        item.setSharedRenderer(self.renderer)
        self.scene().addItem(item)
        self.setSceneRect(item.boundingRect())
        self._fit_timer.start(0)
        return True

    def fit_diagram(self):
        if not self.sceneRect().isEmpty():
            self.fitInView(self.sceneRect(), QtCore.Qt.KeepAspectRatio)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_timer.start(0)

    def wheelEvent(self, event):
        factor = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        if 0.002 <= self.transform().m11() * factor <= 10:
            self.scale(factor, factor)
        event.accept()

    def mouseDoubleClickEvent(self, event):
        self.fit_diagram()
        event.accept()

    def export_png(self, destination, scale=2):
        from plm.frontend.qt.svg_export import export_png
        return export_png(self._svg_text,destination,scale)

    def contextMenuEvent(self, event):
        menu = QtWidgets.QMenu(self)
        export = menu.addAction('导出 PNG…')
        export.setEnabled(bool(self._svg_text))
        if menu.exec_(event.globalPos()) == export:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self,'导出 PNG','clock_tree.png','PNG (*.png)')
            if path:
                if not path.lower().endswith('.png'):
                    path += '.png'
                try:
                    self.export_png(path)
                except (ValueError,OSError) as error:
                    QtWidgets.QMessageBox.warning(self,'导出 PNG 失败',str(error))
