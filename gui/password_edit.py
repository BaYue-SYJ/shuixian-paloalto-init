"""带"眼睛"按钮的密码输入框：点一下切换明文/密文。"""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLineEdit


def _eye_icon(crossed: bool, size: int = 20) -> QIcon:
    """画一个眼睛图标（crossed=True 时带一道斜杠，表示"隐藏中"）。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(QColor("#c8d3e0"))
    pen.setWidthF(1.6)
    p.setPen(pen)

    # 眼型：上下两条弧组成的杏仁形（比椭圆更像眼睛）
    p.drawArc(1, 4, size - 2, size - 8, 20 * 16, 140 * 16)
    p.drawArc(1, 4, size - 2, size - 8, 200 * 16, 140 * 16)
    # 瞳孔
    p.setBrush(QColor("#c8d3e0"))
    p.drawEllipse(size // 2 - 2, size // 2 - 2, 4, 4)

    if crossed:
        pen2 = QPen(QColor("#c8d3e0"))
        pen2.setWidthF(1.8)
        p.setPen(pen2)
        p.drawLine(3, size - 4, size - 3, 4)
    p.end()
    return QIcon(pm)


class PasswordEdit(QLineEdit):
    """密码框 + 右侧眼睛按钮。内部仍是 QLineEdit，text()/setText() 用法不变。"""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setEchoMode(QLineEdit.Password)
        self._action = self.addAction(_eye_icon(crossed=False), QLineEdit.TrailingPosition)
        self._action.setToolTip("显示密码")
        self._action.triggered.connect(self.toggle_visibility)

    def toggle_visibility(self):
        if self.echoMode() == QLineEdit.Password:
            self.setEchoMode(QLineEdit.Normal)
            self._action.setIcon(_eye_icon(crossed=True))
            self._action.setToolTip("隐藏密码")
        else:
            self.setEchoMode(QLineEdit.Password)
            self._action.setIcon(_eye_icon(crossed=False))
            self._action.setToolTip("显示密码")

    def is_visible_text(self) -> bool:
        return self.echoMode() == QLineEdit.Normal
