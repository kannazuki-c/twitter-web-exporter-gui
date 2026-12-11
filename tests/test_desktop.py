"""桌面端：访问控制对话框（用 Qt 的 offscreen 平台，不弹窗）"""
import os

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

from services.access_control import AccessControl, normalize_login_accounts  # noqa: E402


@pytest.fixture(scope='module')
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dialog(qapp):
    from src.utils.AccessControlDialog import AccessControlDialog

    accounts = normalize_login_accounts([
        {'username': 'root', 'password': 'pw', 'role': 'admin'},
        {'username': 'guest', 'password': 'pw2', 'role': 'viewer'},
    ])
    return AccessControlDialog(
        whitelist_enabled=True,
        whitelist_ips=['192.168.1.2'],
        login_enabled=True,
        login_accounts=accounts,
        anonymous_role='viewer'
    ), accounts


def test_settings_round_trip_keeps_hashes(dialog):
    widget, accounts = dialog
    whitelist_enabled, ips, login_enabled, result, anonymous_role = widget.get_settings()

    assert whitelist_enabled and login_enabled and ips == ['192.168.1.2']
    assert anonymous_role == 'viewer'
    assert normalize_login_accounts(result) == accounts


def test_password_hash_is_not_shown(dialog):
    widget, accounts = dialog
    table = widget.account_table
    shown = [table.item(row, 0).text() for row in range(table.rowCount())]
    assert shown == ['root', 'guest']
    assert table.columnCount() == 2


def test_role_can_be_changed(dialog):
    widget, _ = dialog
    combo = widget.account_table.cellWidget(1, 1)
    combo.setCurrentIndex(combo.findData('admin'))
    assert [a['role'] for a in widget.get_settings()[3]] == ['admin', 'admin']


def test_new_account_is_hashed_after_normalizing(dialog):
    widget, _ = dialog
    widget._append_account_row('new', {'password': 'secret'}, 'viewer')

    accounts = normalize_login_accounts(widget.get_settings()[3])

    assert 'secret' not in str(accounts)
    access = AccessControl()
    access.configure(False, login_enabled=True, login_accounts=accounts)
    assert access.verify('new', 'secret')['role'] == 'viewer'
    assert access.verify('root', 'pw')['role'] == 'admin'


def test_reset_password_replaces_hash(dialog, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    widget, _ = dialog
    widget.account_table.selectRow(0)
    monkeypatch.setattr(QInputDialog, 'getText', staticmethod(lambda *args, **kwargs: ('changed', True)))

    widget._on_reset_password_clicked()

    access = AccessControl()
    access.configure(False, login_enabled=True, login_accounts=widget.get_settings()[3])
    assert access.verify('root', 'changed') is not None
    assert access.verify('root', 'pw') is None
    assert access.verify('guest', 'pw2') is not None


def test_duplicate_username_is_rejected(dialog, monkeypatch):
    from PySide6.QtWidgets import QDialog, QMessageBox
    from src.utils import AccessControlDialog as module

    widget, _ = dialog
    warnings = []
    monkeypatch.setattr(QMessageBox, 'warning', staticmethod(lambda *args: warnings.append(args)))
    monkeypatch.setattr(module.AccessAccountDialog, 'exec', lambda self: QDialog.Accepted)
    monkeypatch.setattr(module.AccessAccountDialog, 'get_account', lambda self: ('root', 'x', 'viewer'))

    widget._on_add_account_clicked()

    assert warnings and widget.account_table.rowCount() == 2


def test_main_window_module_imports():
    """MainWindow 从 webserver 导入的名字都还在"""
    import src.utils.MainWindow  # noqa: F401
