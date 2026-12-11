# -*- coding: utf-8 -*-
"""数据库记录表格的模型：视图只为屏幕上的几十行取数据，行数再多也不会创建对应数量的控件"""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from i18n import t
from services.record_scan import STATUS_DOWNLOADED, STATUS_MISSING, RecordRow

COLUMN_KEYS = ('col_id', 'col_created_at', 'col_full_text', 'col_author', 'col_views', 'col_url', 'col_downloaded')
COLUMN_TEXT = 2

# 表格里的正文只显示开头，换行压成空格；完整内容在详情里看
_TEXT_PREVIEW_LENGTH = 200


def one_line(text: str, limit: int = _TEXT_PREVIEW_LENGTH) -> str:
    return ' '.join(text[:limit * 2].split())[:limit]


def status_text(row: RecordRow) -> str:
    if row.status == STATUS_DOWNLOADED:
        return t('yes')
    if row.status != STATUS_MISSING:
        return t('no_media')
    parts = []
    if row.photo_count:
        parts.append(t('images_count', count=row.photo_count))
    if row.video_count:
        parts.append(t('videos_count', count=row.video_count))
    return t('not_downloaded') + '(' + ' '.join(parts) + ')'


class RecordsTableModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows = []  # 全部记录
        self._visible = []  # 过滤后的记录
        self._keyword = ''
        self._only_missing = False

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._visible)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(COLUMN_KEYS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if orientation == Qt.Horizontal:
            return t(COLUMN_KEYS[section])
        return section + 1

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or role not in (Qt.DisplayRole, Qt.ToolTipRole):
            return None
        row = self._visible[index.row()]
        column = index.column()
        if role == Qt.ToolTipRole:
            return row.full_text[:1000] if column == COLUMN_TEXT else None
        return self.cell_text(row, column)

    @staticmethod
    def cell_text(row: RecordRow, column: int) -> str:
        if column == 0:
            return row.tweet_id
        if column == 1:
            return row.created_at
        if column == COLUMN_TEXT:
            return one_line(row.full_text)
        if column == 3:
            return row.author
        if column == 4:
            return row.views
        if column == 5:
            return row.url
        return status_text(row)

    def row_at(self, index: int) -> RecordRow:
        return self._visible[index]

    def set_rows(self, rows):
        self._rows = rows
        self._apply_filter()

    def clear(self):
        self.set_rows([])

    def set_filter(self, keyword: str, only_missing: bool):
        self._keyword = keyword.strip().casefold()
        self._only_missing = only_missing
        self._apply_filter()

    def _matches(self, row: RecordRow) -> bool:
        if self._only_missing and row.status != STATUS_MISSING:
            return False
        if not self._keyword:
            return True
        return any(self._keyword in value.casefold() for value in (row.full_text, row.author, row.tweet_id, row.url))

    def _apply_filter(self):
        self.beginResetModel()
        self._visible = [row for row in self._rows if self._matches(row)]
        self.endResetModel()
