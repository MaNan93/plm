"""PNG export shared by the CLI and the SVG preview."""

import math
import os
from pathlib import Path

from PyQt5 import QtCore, QtGui, QtSvg


def export_png(svg, destination, scale=2):
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError('PNG scale must be a positive finite number')
    # Qt's Windows offscreen plugin may start with an empty font database.
    # Register system fonts before SVG text layout; otherwise PNG contains tofu.
    if not QtGui.QFontDatabase().families() and os.name == 'nt':
        fonts = Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'
        for name in ('arial.ttf','segoeui.ttf'):
            if (fonts/name).is_file():
                QtGui.QFontDatabase.addApplicationFont(str(fonts/name))
    renderer = QtSvg.QSvgRenderer(QtCore.QByteArray(svg.encode('utf-8')))
    if not renderer.isValid():
        raise ValueError('Invalid SVG')
    size = renderer.defaultSize()
    width, height = max(1,round(size.width()*scale)), max(1,round(size.height()*scale))
    if width*height > 64_000_000:
        raise ValueError('PNG exceeds 64 million pixels; use a smaller scale')
    image = QtGui.QImage(width,height,QtGui.QImage.Format_ARGB32)
    if image.isNull():
        raise ValueError('Unable to allocate PNG image')
    image.fill(QtGui.QColor('#FFFFFF'))
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.Antialiasing)
    renderer.render(painter)
    painter.end()
    destination = Path(destination)
    if not image.save(str(destination),'PNG'):
        raise OSError(f'Unable to save PNG: {destination}')
    return width,height
