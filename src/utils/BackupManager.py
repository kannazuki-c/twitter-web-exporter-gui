# -*- coding: utf-8 -*-
# @Author: 神无月可乐
# @Create at: 2025/12/23
"""备份管理器模块

负责备份目的地的配置管理、同步状态检查和同步执行。
使用 robocopy 作为同步引擎，支持增量和镜像模式。
"""
import hashlib
import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Callable

from app_config import load_config, update_config

logger = logging.getLogger(__name__)


class SyncMode(Enum):
    """同步模式"""
    INCREMENTAL = "incremental"  # 增量模式：仅复制新增/更新的文件
    MIRROR = "mirror"  # 镜像模式：完全同步，删除目标中源没有的文件


@dataclass
class BackupDestination:
    """备份目的地配置"""
    path: str  # 目的地路径，支持 UNC 路径如 \\NAS\backup
    
    # 备份内容开关
    sync_databases: bool = True  # 数据库文件
    sync_downloads: bool = True  # 下载文件目录
    sync_profile_images: bool = True  # 头像缓存目录
    sync_restore_points: bool = True  # 还原点目录
    sync_config: bool = True  # 程序配置文件
    
    # 目录同步模式
    downloads_mode: str = "incremental"
    profile_images_mode: str = "incremental"
    restore_points_mode: str = "incremental"
    
    # 运行时状态（不保存）
    enabled: bool = True
    
    def to_dict(self) -> dict:
        """转换为字典（用于保存配置）"""
        return {
            "path": self.path,
            "sync_databases": self.sync_databases,
            "sync_downloads": self.sync_downloads,
            "sync_profile_images": self.sync_profile_images,
            "sync_restore_points": self.sync_restore_points,
            "sync_config": self.sync_config,
            "downloads_mode": self.downloads_mode,
            "profile_images_mode": self.profile_images_mode,
            "restore_points_mode": self.restore_points_mode,
            "enabled": self.enabled,
        }
    
    @classmethod
    def from_dict(cls, data: dict) -> "BackupDestination":
        """从字典创建实例"""
        return cls(
            path=data.get("path", ""),
            sync_databases=data.get("sync_databases", True),
            sync_downloads=data.get("sync_downloads", True),
            sync_profile_images=data.get("sync_profile_images", True),
            sync_restore_points=data.get("sync_restore_points", True),
            sync_config=data.get("sync_config", True),
            downloads_mode=data.get("downloads_mode", "incremental"),
            profile_images_mode=data.get("profile_images_mode", "incremental"),
            restore_points_mode=data.get("restore_points_mode", "incremental"),
            enabled=data.get("enabled", True),
        )


@dataclass
class SyncCheckResult:
    """同步检查结果"""
    destination: BackupDestination
    needs_sync: bool = False
    accessible: bool = True  # 目的地是否可访问
    error: str = ""
    
    # 详细信息
    missing_files: list = field(default_factory=list)  # 缺失的文件列表
    hash_mismatch: list = field(default_factory=list)  # 哈希不匹配的文件
    
    # 按类型统计
    databases_need_sync: bool = False
    downloads_need_sync: bool = False
    profile_images_need_sync: bool = False
    restore_points_need_sync: bool = False
    config_need_sync: bool = False


@dataclass
class SyncProgress:
    """同步进度"""
    destination_path: str = ""
    current_file: str = ""
    total_files: int = 0
    completed_files: int = 0
    percentage: int = 0
    status: str = ""  # checking, syncing, completed, error, cancelled


# 最近一次同步时间单独存放：配置文件本身会被同步，写进去的话同步刚结束就和目的地不一致了
_LAST_SYNC_FILE = "backup_state.json"


def _record_last_sync():
    try:
        with open(_LAST_SYNC_FILE, "w", encoding="utf-8") as f:
            json.dump({"last_sync_at": time.time()}, f)
    except OSError:
        logger.warning("无法记录备份时间", exc_info=True)


def read_last_sync_at() -> float:
    """最近一次成功同步的时间（秒级时间戳），从未同步时返回 0"""
    try:
        with open(_LAST_SYNC_FILE, encoding="utf-8") as f:
            return float(json.load(f).get("last_sync_at", 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0.0


class BackupManager:
    """备份管理器"""
    
    CONFIG_FILE = "twegui_conf.ini"
    
    def __init__(self):
        self.destinations: list[BackupDestination] = []
        self._cancelled = False
        
        # 加载配置
        config = load_config()
        
        # 获取当前工作目录（程序运行目录）
        cwd = os.getcwd()
        
        # 数据库路径（从配置读取，相对路径基于当前工作目录）
        main_db = config.get('database', 'main_db', fallback='tweets.sqlite')
        deleted_db = config.get('database', 'deleted_db', fallback='deleted.sqlite')
        
        if not os.path.isabs(main_db):
            main_db = os.path.join(cwd, main_db)
        if not os.path.isabs(deleted_db):
            deleted_db = os.path.join(cwd, deleted_db)
        
        self._main_db_path = main_db
        self._deleted_db_path = deleted_db
        
        # 配置文件路径（从 downloader 模块获取实际路径）
        from app_config import get_config_path
        self._config_path = get_config_path()
        
        # downloads 目录路径（从配置读取）
        self._downloads_path = config.get('download', 'base_path', fallback=os.path.join(cwd, 'downloads'))
        
        # profile_images 目录路径（在当前工作目录下）
        self._profile_images_path = os.path.join(cwd, 'profile_images')
        
        # restore_point 目录路径（在当前工作目录下，注意是单数）
        self._restore_point_path = os.path.join(cwd, 'restore_point')
        
        self.load_destinations()
    
    def load_destinations(self):
        """从配置文件加载目的地列表"""
        config = load_config()
        destinations_json = config.get("backup", "destinations", fallback="[]")
        try:
            destinations_data = json.loads(destinations_json)
            self.destinations = [BackupDestination.from_dict(d) for d in destinations_data]
        except (json.JSONDecodeError, TypeError):
            self.destinations = []
    
    def save_destinations(self):
        """保存目的地列表到配置文件"""
        destinations_data = [d.to_dict() for d in self.destinations]
        update_config({"backup": {"destinations": json.dumps(destinations_data, ensure_ascii=False)}})
    
    def add_destination(self, destination: BackupDestination):
        """添加目的地"""
        self.destinations.append(destination)
        self.save_destinations()
    
    def remove_destination(self, index: int):
        """移除目的地"""
        if 0 <= index < len(self.destinations):
            self.destinations.pop(index)
            self.save_destinations()
    
    def update_destination(self, index: int, destination: BackupDestination):
        """更新目的地配置"""
        if 0 <= index < len(self.destinations):
            self.destinations[index] = destination
            self.save_destinations()
    
    @staticmethod
    def calculate_file_hash(filepath: str) -> Optional[str]:
        """计算文件的 MD5 哈希值"""
        if not os.path.exists(filepath):
            return None
        try:
            hasher = hashlib.md5()
            with open(filepath, 'rb') as f:
                for chunk in iter(lambda: f.read(65536), b''):
                    hasher.update(chunk)
            return hasher.hexdigest()
        except (IOError, OSError):
            return None
    
    @staticmethod
    def _compare_sqlite_databases(src_path: str, dst_path: str) -> bool:
        """比较两个 SQLite 数据库是否一致
        
        使用 SQLite 的 page count 和 schema hash 来比较，
        这样可以正确处理 WAL 模式下的数据库。
        
        Returns:
            True 如果数据库内容一致，False 否则
        """
        import sqlite3
        
        try:
            # 连接源数据库（只读模式）
            src_conn = sqlite3.connect(f'file:{src_path}?mode=ro', uri=True)
            src_cursor = src_conn.cursor()
            
            # 连接目的地数据库（只读模式）
            dst_conn = sqlite3.connect(f'file:{dst_path}?mode=ro', uri=True)
            dst_cursor = dst_conn.cursor()
            
            # 比较记录数
            src_cursor.execute("SELECT COUNT(*) FROM tweets")
            src_count = src_cursor.fetchone()[0]
            
            dst_cursor.execute("SELECT COUNT(*) FROM tweets")
            dst_count = dst_cursor.fetchone()[0]
            
            if src_count != dst_count:
                src_conn.close()
                dst_conn.close()
                return False
            
            # 比较最新记录的 ID（如果有记录的话）
            if src_count > 0:
                src_cursor.execute("SELECT id FROM tweets ORDER BY doc_id DESC LIMIT 1")
                src_latest = src_cursor.fetchone()[0]
                
                dst_cursor.execute("SELECT id FROM tweets ORDER BY doc_id DESC LIMIT 1")
                dst_latest = dst_cursor.fetchone()[0]
                
                if src_latest != dst_latest:
                    src_conn.close()
                    dst_conn.close()
                    return False
            
            src_conn.close()
            dst_conn.close()
            return True
            
        except sqlite3.Error:
            # 如果无法用 SQLite 比较，回退到文件哈希比较
            src_hash = BackupManager.calculate_file_hash(src_path)
            dst_hash = BackupManager.calculate_file_hash(dst_path)
            return src_hash == dst_hash
        except Exception:
            return False
    
    @staticmethod
    def scan_directory(dirpath: str) -> set:
        """快速扫描目录，返回所有文件的相对路径集合"""
        files = set()
        if not os.path.exists(dirpath):
            return files
        try:
            for entry in os.scandir(dirpath):
                if entry.is_file():
                    files.add(entry.name)
                elif entry.is_dir():
                    # 递归扫描子目录
                    subdir_files = BackupManager.scan_directory(entry.path)
                    for f in subdir_files:
                        files.add(os.path.join(entry.name, f))
        except (OSError, PermissionError):
            pass
        return files
    
    def check_destination_accessible(self, destination: BackupDestination, timeout: int = 10) -> bool:
        """检查目的地路径是否可访问（对于网络路径检查父目录）"""
        path = destination.path
        try:
            if path.startswith("\\\\"):
                # UNC 路径，检查网络共享根目录是否可访问
                # 例如 \\NAS\backup\twitter -> 检查 \\NAS\backup 是否可访问
                parts = path.replace("\\\\", "").split("\\")
                if len(parts) >= 2:
                    # 至少需要 \\server\share
                    root_share = f"\\\\{parts[0]}\\{parts[1]}"
                    return os.path.exists(root_share)
                return False
            else:
                # 本地路径，检查父目录是否存在（或路径本身是否存在）
                if os.path.exists(path):
                    return True
                # 检查父目录是否可写
                parent = os.path.dirname(path)
                return os.path.exists(parent) and os.access(parent, os.W_OK)
        except (OSError, PermissionError):
            return False
    
    def check_destination_status(self, destination: BackupDestination) -> SyncCheckResult:
        """检查单个目的地的同步状态"""
        result = SyncCheckResult(destination=destination)
        
        # 检查目的地是否可访问
        if not self.check_destination_accessible(destination):
            result.accessible = False
            result.error = "目的地不可访问"
            return result
        
        # 标记目的地目录是否存在（不在检查阶段创建）
        dest_exists = os.path.exists(destination.path)
        
        # 检查数据库文件
        if destination.sync_databases:
            db_files = [
                (self._main_db_path, "main.sqlite"),
                (self._deleted_db_path, "deleted.sqlite"),
            ]
            for src_path, dest_name in db_files:
                dst_path = os.path.join(destination.path, dest_name)
                
                if os.path.exists(src_path):
                    # 如果目的地目录不存在，肯定需要同步
                    if not dest_exists:
                        result.missing_files.append(dest_name)
                        result.databases_need_sync = True
                    elif not os.path.exists(dst_path):
                        result.missing_files.append(dest_name)
                        result.databases_need_sync = True
                    else:
                        # 使用 SQLite 安全比较（考虑 WAL 模式）
                        if not self._compare_sqlite_databases(src_path, dst_path):
                            result.hash_mismatch.append(dest_name)
                            result.databases_need_sync = True
        
        # 检查配置文件
        if destination.sync_config:
            src_path = self._config_path
            dst_path = os.path.join(destination.path, self.CONFIG_FILE)
            
            if os.path.exists(src_path):
                # 如果目的地目录不存在，肯定需要同步
                if not dest_exists:
                    result.missing_files.append(self.CONFIG_FILE)
                    result.config_need_sync = True
                else:
                    src_hash = self.calculate_file_hash(src_path)
                    dst_hash = self.calculate_file_hash(dst_path)
                    
                    if dst_hash is None:
                        result.missing_files.append(self.CONFIG_FILE)
                        result.config_need_sync = True
                    elif src_hash != dst_hash:
                        result.hash_mismatch.append(self.CONFIG_FILE)
                        result.config_need_sync = True
        
        # 检查目录（仅检查是否有缺失文件，不比较内容）
        dir_checks = [
            (destination.sync_downloads, self._downloads_path, "downloads", "downloads_need_sync"),
            (destination.sync_profile_images, self._profile_images_path, "profile_images", "profile_images_need_sync"),
            (destination.sync_restore_points, self._restore_point_path, "restore_point", "restore_points_need_sync"),
        ]
        
        for should_check, src_dir, dest_dir_name, attr_name in dir_checks:
            if should_check:
                dst_dir = os.path.join(destination.path, dest_dir_name)
                
                if os.path.exists(src_dir):
                    src_files = self.scan_directory(src_dir)
                    dst_files = self.scan_directory(dst_dir)
                    
                    # 找出源有但目的地没有的文件
                    missing = src_files - dst_files
                    if missing:
                        for f in list(missing)[:10]:  # 最多显示10个
                            result.missing_files.append(f"{dest_dir_name}/{f}")
                        if len(missing) > 10:
                            result.missing_files.append(f"...及其他 {len(missing) - 10} 个文件")
                        setattr(result, attr_name, True)
        
        # 汇总是否需要同步
        result.needs_sync = (
            result.databases_need_sync or
            result.downloads_need_sync or
            result.profile_images_need_sync or
            result.restore_points_need_sync or
            result.config_need_sync
        )
        
        return result
    
    def check_all_status(self) -> list[SyncCheckResult]:
        """检查所有目的地的同步状态"""
        results = []
        for dest in self.destinations:
            if dest.enabled:
                result = self.check_destination_status(dest)
                results.append(result)
        return results
    
    def get_sync_summary(self, results: list[SyncCheckResult]) -> tuple[int, int]:
        """获取同步摘要：(需要同步的数量, 总数量)"""
        needs_sync = sum(1 for r in results if r.needs_sync)
        return needs_sync, len(results)
    
    def cancel_sync(self):
        """取消同步"""
        self._cancelled = True
    
    def sync_destination(
        self,
        destination: BackupDestination,
        progress_callback: Optional[Callable[[SyncProgress], None]] = None
    ) -> tuple[bool, str]:
        """同步单个目的地
        
        Args:
            destination: 目的地配置
            progress_callback: 进度回调函数
            
        Returns:
            (成功, 消息/错误)
        """
        self._cancelled = False
        progress = SyncProgress(destination_path=destination.path, status="syncing")
        
        def update_progress(**kwargs):
            for k, v in kwargs.items():
                setattr(progress, k, v)
            if progress_callback:
                progress_callback(progress)
        
        try:
            # 确保目的地目录存在
            os.makedirs(destination.path, exist_ok=True)
            
            total_items = 0
            completed_items = 0
            
            # 统计需要同步的项目数
            if destination.sync_databases:
                total_items += 2  # main.sqlite, deleted.sqlite
            if destination.sync_config:
                total_items += 1
            if destination.sync_downloads:
                total_items += 1
            if destination.sync_profile_images:
                total_items += 1
            if destination.sync_restore_points:
                total_items += 1
            
            update_progress(total_files=total_items, completed_files=0, percentage=0)
            
            # 同步数据库文件
            if destination.sync_databases:
                db_files = [
                    (self._main_db_path, "main.sqlite"),
                    (self._deleted_db_path, "deleted.sqlite"),
                ]
                for src_path, dest_name in db_files:
                    if self._cancelled:
                        update_progress(status="cancelled")
                        return False, "已取消"
                    
                    if os.path.exists(src_path):
                        update_progress(current_file=dest_name)
                        success, msg = self._sync_file(src_path, destination.path, dest_name)
                        if not success:
                            return False, f"同步 {dest_name} 失败: {msg}"
                    
                    completed_items += 1
                    update_progress(
                        completed_files=completed_items,
                        percentage=int(completed_items / total_items * 100)
                    )
            
            # 同步配置文件
            if destination.sync_config:
                if self._cancelled:
                    update_progress(status="cancelled")
                    return False, "已取消"
                
                src_path = self._config_path
                if os.path.exists(src_path):
                    update_progress(current_file=self.CONFIG_FILE)
                    success, msg = self._sync_file(src_path, destination.path, self.CONFIG_FILE)
                    if not success:
                        return False, f"同步 {self.CONFIG_FILE} 失败: {msg}"
                
                completed_items += 1
                update_progress(
                    completed_files=completed_items,
                    percentage=int(completed_items / total_items * 100)
                )
            
            # 同步目录
            dir_syncs = [
                (destination.sync_downloads, self._downloads_path, "downloads", destination.downloads_mode),
                (destination.sync_profile_images, self._profile_images_path, "profile_images", destination.profile_images_mode),
                (destination.sync_restore_points, self._restore_point_path, "restore_point", destination.restore_points_mode),
            ]
            
            for should_sync, src_dir, dest_dir_name, mode in dir_syncs:
                if should_sync:
                    if self._cancelled:
                        update_progress(status="cancelled")
                        return False, "已取消"
                    
                    dst_dir = os.path.join(destination.path, dest_dir_name)
                    
                    if os.path.exists(src_dir):
                        update_progress(current_file=dest_dir_name)
                        success, msg = self._sync_directory(src_dir, dst_dir, mode)
                        if not success:
                            return False, f"同步 {dest_dir_name} 失败: {msg}"
                    
                    completed_items += 1
                    update_progress(
                        completed_files=completed_items,
                        percentage=int(completed_items / total_items * 100)
                    )
            
            _record_last_sync()
            update_progress(status="completed", percentage=100)
            return True, "同步完成"
            
        except Exception as e:
            update_progress(status="error")
            return False, str(e)
    
    def _sync_file(self, src_path: str, dst_dir: str, dest_filename: str) -> tuple[bool, str]:
        """复制单个文件到目的地（支持重命名）
        
        Args:
            src_path: 源文件完整路径
            dst_dir: 目的地目录
            dest_filename: 目的地文件名（可与源文件名不同）
        
        Returns:
            (成功, 错误消息)
        """
        import shutil
        
        try:
            # 确保目的地目录存在
            os.makedirs(dst_dir, exist_ok=True)
            
            dst_path = os.path.join(dst_dir, dest_filename)
            
            # 对于 SQLite 数据库文件，使用 SQLite 的 backup API 更安全
            if src_path.endswith('.sqlite'):
                return self._backup_sqlite_file(src_path, dst_path)
            
            # 普通文件直接复制
            shutil.copy2(src_path, dst_path)
            return True, ""
            
        except PermissionError as e:
            return False, f"权限不足: {e}"
        except FileNotFoundError as e:
            return False, f"文件未找到: {e}"
        except Exception as e:
            return False, str(e)
    
    def _backup_sqlite_file(self, src_path: str, dst_path: str) -> tuple[bool, str]:
        """安全地备份 SQLite 数据库文件
        
        使用 SQLite 的 backup API，可以在数据库被使用时安全复制
        """
        import sqlite3
        
        try:
            # 连接源数据库（只读模式）
            src_conn = sqlite3.connect(f'file:{src_path}?mode=ro', uri=True)
            
            # 确保目的地目录存在
            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            
            # 连接目的地数据库（如果存在则覆盖）
            dst_conn = sqlite3.connect(dst_path)
            
            # 使用 backup API 复制
            src_conn.backup(dst_conn)
            # 主库是 WAL 模式，备份副本切回单文件模式，避免依赖 -wal/-shm 伴随文件
            dst_conn.execute('PRAGMA journal_mode=DELETE')
            
            dst_conn.close()
            src_conn.close()
            
            return True, ""
            
        except sqlite3.Error as e:
            return False, f"SQLite 错误: {e}"
        except Exception as e:
            return False, str(e)
    
    # 镜像模式下，源目录文件数低于目标的这个比例时拒绝同步
    MIRROR_MIN_SOURCE_RATIO = 0.5

    def _check_mirror_safety(self, src_dir: str, dst_dir: str) -> Optional[str]:
        """镜像（/MIR）会删除目标中源没有的文件。源目录被清空/换盘/挂载失败时，
        一次同步就会把备份一起清空，所以源文件明显少于目标时拒绝执行，返回原因。"""
        dst_count = len(self.scan_directory(dst_dir))
        if dst_count == 0:
            return None
        src_count = len(self.scan_directory(src_dir))
        if src_count < dst_count * self.MIRROR_MIN_SOURCE_RATIO:
            return (
                f"镜像同步已中止：源目录只有 {src_count} 个文件，而备份中有 {dst_count} 个。"
                f"继续执行会删除备份里的大量文件。请确认源目录 {src_dir} 是否正常；"
                f"如确实需要，请先改用增量模式或手动处理。"
            )
        return None

    def _sync_directory(self, src_dir: str, dst_dir: str, mode: str) -> tuple[bool, str]:
        """使用 robocopy 同步目录"""
        if mode == "mirror":
            reason = self._check_mirror_safety(src_dir, dst_dir)
            if reason:
                logger.error(reason)
                return False, reason

        # 确保目的地目录存在
        os.makedirs(dst_dir, exist_ok=True)
        
        # 构建 robocopy 命令
        cmd = [
            "robocopy",
            src_dir,
            dst_dir,
            "/E",     # 复制子目录，包括空目录
            "/MT:4",  # 4线程
            "/R:3",   # 重试3次
            "/W:5",   # 重试间隔5秒
            "/NP",    # 不显示进度百分比
        ]
        
        if mode == "mirror":
            # 镜像模式：完全同步，删除目标中源没有的文件
            cmd.append("/MIR")
            # /MIR 已包含 /E，移除重复
            cmd.remove("/E")
        else:
            # 增量模式：仅复制新增/更新的文件
            cmd.append("/XO")  # 排除较旧的文件
        
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                timeout=3600,  # 1小时超时
            )
            # robocopy 返回码: 0-7 表示成功或部分成功, >=8 表示错误
            if result.returncode >= 8:
                try:
                    error_msg = result.stderr.decode('gbk')
                except UnicodeDecodeError:
                    error_msg = result.stderr.decode('utf-8', errors='ignore')
                return False, error_msg
            return True, ""
        except subprocess.TimeoutExpired:
            return False, "操作超时"
        except Exception as e:
            return False, str(e)
    
    def sync_all(
        self,
        progress_callback: Optional[Callable[[SyncProgress], None]] = None
    ) -> list[tuple[BackupDestination, bool, str]]:
        """同步所有需要同步的目的地
        
        Returns:
            [(目的地, 成功, 消息), ...]
        """
        results = []
        for dest in self.destinations:
            if dest.enabled:
                success, msg = self.sync_destination(dest, progress_callback)
                results.append((dest, success, msg))
                if self._cancelled:
                    break
        return results

