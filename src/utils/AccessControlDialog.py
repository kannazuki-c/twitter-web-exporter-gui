# -*- coding: utf-8 -*-
"""
访问控制对话框
用于配置 Web 服务器访问控制（IP 白名单 + 用户登录）
"""

import ipaddress

from PySide6.QtWidgets import (
	QApplication, QDialog, QVBoxLayout, QHBoxLayout, QCheckBox, QPushButton,
	QListWidget, QLabel, QInputDialog, QMessageBox, QDialogButtonBox,
	QTableWidget, QTableWidgetItem, QAbstractItemView, QFormLayout,
	QLineEdit, QFrame, QHeaderView, QComboBox
)
from PySide6.QtCore import Qt

from i18n import t
from services.access_control import ROLE_ADMIN, ROLE_VIEWER

# 表格里每行账户的密码：已保存的账户只有哈希，新增或重置时才有明文（确定后才会被哈希）
_PASSWORD_ROLE = Qt.UserRole


def _create_role_combo(role: str) -> QComboBox:
	combo = QComboBox()
	combo.addItem(t('access_role_admin'), ROLE_ADMIN)
	combo.addItem(t('access_role_viewer'), ROLE_VIEWER)
	combo.setCurrentIndex(combo.findData(role))
	return combo


class AccessAccountDialog(QDialog):
	"""新增访问账户对话框"""

	def __init__(self, parent=None):
		super().__init__(parent)
		self.setWindowTitle(t('access_login_add_title'))
		self.setModal(True)
		self.resize(360, 170)
		self._setup_ui()

	def _setup_ui(self):
		layout = QVBoxLayout(self)
		form_layout = QFormLayout()

		self.username_edit = QLineEdit()
		self.password_edit = QLineEdit()
		# 按需求保留明文输入，不做额外限制
		self.password_edit.setEchoMode(QLineEdit.Normal)

		self.role_combo = _create_role_combo(ROLE_VIEWER)

		form_layout.addRow(t('access_login_username_label'), self.username_edit)
		form_layout.addRow(t('access_login_password_label'), self.password_edit)
		form_layout.addRow(t('access_login_role_label'), self.role_combo)
		layout.addLayout(form_layout)

		button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
		button_box.accepted.connect(self.accept)
		button_box.rejected.connect(self.reject)
		layout.addWidget(button_box)

	def get_account(self) -> tuple[str, str, str]:
		return self.username_edit.text(), self.password_edit.text(), self.role_combo.currentData()


class AccessControlDialog(QDialog):
	"""访问控制设置对话框"""

	def __init__(
		self,
		whitelist_enabled: bool = False,
		whitelist_ips: list[str] | None = None,
		login_enabled: bool = False,
		login_accounts: list[dict] | None = None,
		anonymous_role: str = ROLE_ADMIN,
		parent=None
	):
		super().__init__(parent)
		self.setWindowTitle(t('access_control_title'))
		self.resize(560, 620)
		self.setModal(True)

		self._setup_ui()
		self.enable_whitelist_checkbox.setChecked(bool(whitelist_enabled))
		for ip_text in whitelist_ips or []:
			self.add_whitelist_ip(ip_text)

		self.enable_login_checkbox.setChecked(bool(login_enabled))
		for account in login_accounts or []:
			self._append_account_row(
				account.get('username', ''),
				{'password_hash': account.get('password_hash', '')},
				account.get('role', ROLE_ADMIN)
			)

		self.anonymous_viewer_checkbox.setChecked(anonymous_role == ROLE_VIEWER)

		self._update_enabled_state()

	def _setup_ui(self):
		layout = QVBoxLayout(self)

		self.enable_whitelist_checkbox = QCheckBox(t('access_whitelist_enable'))
		self.enable_whitelist_checkbox.stateChanged.connect(self._update_enabled_state)
		layout.addWidget(self.enable_whitelist_checkbox)

		hint_label = QLabel(t('access_whitelist_loopback_hint'))
		hint_label.setWordWrap(True)
		hint_label.setStyleSheet("color: gray;")
		layout.addWidget(hint_label)

		button_layout = QHBoxLayout()
		self.add_ip_button = QPushButton(t('access_whitelist_add_btn'))
		self.add_ip_button.clicked.connect(self._on_add_ip_clicked)
		button_layout.addWidget(self.add_ip_button)

		self.delete_selected_button = QPushButton(t('access_whitelist_delete_selected_btn'))
		self.delete_selected_button.clicked.connect(self._on_delete_selected_clicked)
		button_layout.addWidget(self.delete_selected_button)

		self.copy_selected_button = QPushButton(t('access_whitelist_copy_selected_btn'))
		self.copy_selected_button.clicked.connect(self._on_copy_selected_clicked)
		button_layout.addWidget(self.copy_selected_button)
		button_layout.addStretch()
		layout.addLayout(button_layout)

		list_label = QLabel(t('access_whitelist_list_label'))
		layout.addWidget(list_label)

		self.ip_list_widget = QListWidget()
		self.ip_list_widget.setSelectionMode(QListWidget.ExtendedSelection)
		self.ip_list_widget.itemSelectionChanged.connect(self._update_selection_buttons_state)
		layout.addWidget(self.ip_list_widget)

		separator = QFrame()
		separator.setFrameShape(QFrame.HLine)
		separator.setFrameShadow(QFrame.Sunken)
		layout.addWidget(separator)

		self.enable_login_checkbox = QCheckBox(t('access_login_enable'))
		self.enable_login_checkbox.stateChanged.connect(self._update_enabled_state)
		layout.addWidget(self.enable_login_checkbox)

		login_hint_label = QLabel(t('access_login_hint'))
		login_hint_label.setWordWrap(True)
		login_hint_label.setStyleSheet("color: gray;")
		layout.addWidget(login_hint_label)

		account_button_layout = QHBoxLayout()
		self.add_account_button = QPushButton(t('access_login_add_account_btn'))
		self.add_account_button.clicked.connect(self._on_add_account_clicked)
		account_button_layout.addWidget(self.add_account_button)

		self.reset_password_button = QPushButton(t('access_login_reset_password_btn'))
		self.reset_password_button.clicked.connect(self._on_reset_password_clicked)
		account_button_layout.addWidget(self.reset_password_button)

		self.delete_account_button = QPushButton(t('access_login_delete_selected_btn'))
		self.delete_account_button.clicked.connect(self._on_delete_selected_accounts_clicked)
		account_button_layout.addWidget(self.delete_account_button)
		account_button_layout.addStretch()
		layout.addLayout(account_button_layout)

		account_list_label = QLabel(t('access_login_accounts_label'))
		layout.addWidget(account_list_label)

		self.account_table = QTableWidget(0, 2)
		self.account_table.setHorizontalHeaderLabels([
			t('access_login_col_username'),
			t('access_login_col_role')
		])
		self.account_table.setSelectionBehavior(QAbstractItemView.SelectRows)
		self.account_table.setSelectionMode(QAbstractItemView.ExtendedSelection)
		self.account_table.itemSelectionChanged.connect(self._update_selection_buttons_state)
		header = self.account_table.horizontalHeader()
		header.setSectionResizeMode(0, QHeaderView.Stretch)
		header.setSectionResizeMode(1, QHeaderView.Stretch)
		layout.addWidget(self.account_table)

		# 关闭登录时访问者没有身份，用这个选项决定其权限
		self.anonymous_viewer_checkbox = QCheckBox(t('access_anonymous_viewer'))
		layout.addWidget(self.anonymous_viewer_checkbox)

		anonymous_hint_label = QLabel(t('access_anonymous_hint'))
		anonymous_hint_label.setWordWrap(True)
		anonymous_hint_label.setStyleSheet("color: gray;")
		layout.addWidget(anonymous_hint_label)

		button_box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
		button_box.accepted.connect(self.accept)
		button_box.rejected.connect(self.reject)
		layout.addWidget(button_box)

	def _normalize_ip(self, ip_text: str) -> str:
		"""标准化 IP 文本"""
		try:
			addr = ipaddress.ip_address((ip_text or '').strip())
			if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
				addr = addr.ipv4_mapped
			return str(addr)
		except ValueError:
			return ''

	def _has_ip(self, ip_text: str) -> bool:
		"""检查列表中是否已存在该 IP"""
		for i in range(self.ip_list_widget.count()):
			if self.ip_list_widget.item(i).text() == ip_text:
				return True
		return False

	def add_whitelist_ip(self, ip_text: str) -> bool:
		"""向列表中添加白名单 IP"""
		normalized_ip = self._normalize_ip(ip_text)
		if not normalized_ip:
			return False
		if self._has_ip(normalized_ip):
			return True
		self.ip_list_widget.addItem(normalized_ip)
		return True

	def _has_username(self, username: str) -> bool:
		"""检查账户列表中是否已存在同名账户"""
		for row in range(self.account_table.rowCount()):
			existing_user = self.account_table.item(row, 0)
			if existing_user and existing_user.text() == username:
				return True
		return False

	def _append_account_row(self, username: str, credential: dict, role: str):
		"""向表格添加一行。credential 是 {'password': 明文} 或 {'password_hash': 哈希}"""
		row = self.account_table.rowCount()
		self.account_table.insertRow(row)
		username_item = QTableWidgetItem(username)
		username_item.setFlags(username_item.flags() & ~Qt.ItemIsEditable)
		username_item.setData(_PASSWORD_ROLE, credential)
		self.account_table.setItem(row, 0, username_item)
		self.account_table.setCellWidget(row, 1, _create_role_combo(role))

	def _on_add_ip_clicked(self):
		"""添加 IP 按钮回调"""
		ip_text, ok = QInputDialog.getText(
			self,
			t('access_whitelist_add_title'),
			t('access_whitelist_add_label')
		)
		if not ok:
			return

		raw_ip_text = (ip_text or '').strip()
		if not raw_ip_text:
			return

		normalized_ip = self._normalize_ip(raw_ip_text)
		if not normalized_ip:
			QMessageBox.warning(
				self,
				t('error'),
				t('access_whitelist_invalid_ip', ip=raw_ip_text)
			)
			return

		if not self._has_ip(normalized_ip):
			self.ip_list_widget.addItem(normalized_ip)

	def _on_add_account_clicked(self):
		"""添加账户按钮回调"""
		dialog = AccessAccountDialog(self)
		if dialog.exec() != QDialog.Accepted:
			return
		username, password, role = dialog.get_account()
		if self._has_username(username):
			QMessageBox.warning(self, t('error'), t('access_login_duplicate_username', username=username))
			return
		self._append_account_row(username, {'password': password}, role)

	def _on_reset_password_clicked(self):
		"""重置选中账户的密码（已保存的只有哈希，无法查看原密码）"""
		selected_rows = sorted({item.row() for item in self.account_table.selectedItems()})
		if len(selected_rows) != 1:
			return
		username_item = self.account_table.item(selected_rows[0], 0)
		password, ok = QInputDialog.getText(
			self,
			t('access_login_reset_password_btn'),
			t('access_login_reset_password_label', username=username_item.text())
		)
		if ok:
			username_item.setData(_PASSWORD_ROLE, {'password': password})

	def _on_delete_selected_clicked(self):
		"""删除选中 IP 按钮回调"""
		selected_items = self.ip_list_widget.selectedItems()
		if not selected_items:
			return
		for item in selected_items:
			row = self.ip_list_widget.row(item)
			self.ip_list_widget.takeItem(row)
		self._update_selection_buttons_state()

	def _on_delete_selected_accounts_clicked(self):
		"""删除选中账户按钮回调"""
		selected_rows = sorted({item.row() for item in self.account_table.selectedItems()}, reverse=True)
		if not selected_rows:
			return
		for row in selected_rows:
			self.account_table.removeRow(row)
		self._update_selection_buttons_state()

	def _on_copy_selected_clicked(self):
		"""复制选中 IP 按钮回调"""
		selected_items = sorted(self.ip_list_widget.selectedItems(), key=self.ip_list_widget.row)
		if not selected_items:
			return

		selected_ips = []
		for item in selected_items:
			ip_text = item.text().strip()
			if ip_text:
				selected_ips.append(ip_text)

		if not selected_ips:
			return

		QApplication.clipboard().setText('\n'.join(selected_ips))

	def _update_enabled_state(self):
		"""根据启用状态更新控件可用性"""
		whitelist_enabled = self.enable_whitelist_checkbox.isChecked()
		self.add_ip_button.setEnabled(whitelist_enabled)
		self.ip_list_widget.setEnabled(whitelist_enabled)

		login_enabled = self.enable_login_checkbox.isChecked()
		self.add_account_button.setEnabled(login_enabled)
		self.account_table.setEnabled(login_enabled)
		self.anonymous_viewer_checkbox.setEnabled(not login_enabled)
		self._update_selection_buttons_state()

	def _update_selection_buttons_state(self):
		"""更新选中相关按钮可用性"""
		whitelist_item_selected = self.enable_whitelist_checkbox.isChecked() and len(self.ip_list_widget.selectedItems()) > 0
		self.delete_selected_button.setEnabled(whitelist_item_selected)
		self.copy_selected_button.setEnabled(whitelist_item_selected)

		login_item_selected = self.enable_login_checkbox.isChecked() and len(self.account_table.selectedItems()) > 0
		self.delete_account_button.setEnabled(login_item_selected)
		selected_rows = {item.row() for item in self.account_table.selectedItems()}
		self.reset_password_button.setEnabled(login_item_selected and len(selected_rows) == 1)

	def get_settings(self) -> tuple[bool, list[str], bool, list[dict], str]:
		"""获取对话框设置结果"""
		whitelist_ips = []
		for i in range(self.ip_list_widget.count()):
			ip_text = self.ip_list_widget.item(i).text().strip()
			if ip_text:
				whitelist_ips.append(ip_text)

		login_accounts = []
		for row in range(self.account_table.rowCount()):
			username_item = self.account_table.item(row, 0)
			login_accounts.append({
				'username': username_item.text(),
				'role': self.account_table.cellWidget(row, 1).currentData(),
				**username_item.data(_PASSWORD_ROLE)
			})

		return (
			self.enable_whitelist_checkbox.isChecked(),
			whitelist_ips,
			self.enable_login_checkbox.isChecked(),
			login_accounts,
			ROLE_VIEWER if self.anonymous_viewer_checkbox.isChecked() else ROLE_ADMIN
		)
