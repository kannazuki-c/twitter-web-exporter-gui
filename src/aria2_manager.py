# -*- coding: utf-8 -*-
"""aria2c 进程管理和下载失败日志。不依赖 Qt，后台服务和桌面端共用"""

import datetime
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, List, Optional

import aria2p

from app_config import load_config

logger = logging.getLogger(__name__)

# 全局 aria2 管理器实例
global_aria2_manager = None

# aria2 下载失败追加日志（与 twegui_conf.ini 同目录，便于排查）
_aria2_fail_log_lock = threading.Lock()


def get_aria2_failure_log_path() -> str:
	"""aria2 失败日志路径（当前工作目录下）"""
	return os.path.join(os.getcwd(), "aria2_download_failures.log")


def append_aria2_failure_log(
	source: str,
	kind: str,
	*,
	url: str = "",
	download_dir: str = "",
	file_name: str = "",
	gid: Optional[str] = None,
	detail: str = "",
	record_id: str = "",
	extra_formatter: Optional[Callable[[], str]] = None,
):
	"""
	将一次 aria2 相关失败写入外部日志文件；写入失败不影响主流程。

	:param source: 调用来源标识，如 gui_monitor / web_enqueue / add_download。
	:param kind: 失败类别简述（英文短码亦可），如 aria2_error、enqueue_failed。
	"""
	lines = [
		"--------------------------------------------------------------------------------",
		f"时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]}",
		f"来源: {source}",
		f"类别: {kind}",
	]
	if gid:
		lines.append(f"GID: {gid}")
	if record_id:
		lines.append(f"推文/记录 ID: {record_id}")
	if url:
		lines.append(f"URL: {url}")
	if download_dir:
		lines.append(f"保存目录: {download_dir}")
	if file_name:
		lines.append(f"文件名: {file_name}")
	if detail:
		lines.append(f"详情: {detail}")
	if extra_formatter:
		try:
			extra = extra_formatter()
			if extra:
				lines.append(f"补充: {extra}")
		except Exception:
			pass
	lines.append("")

	logger.warning('aria2 失败 [%s/%s] %s %s', source, kind, file_name or url, detail)
	with _aria2_fail_log_lock:
		try:
			with open(get_aria2_failure_log_path(), "a", encoding="utf-8") as lf:
				lf.write("\n".join(lines))
		except Exception:
			pass


def _head_http_status(url: str, timeout: float = 2.0) -> Optional[int]:
	"""
	对 URL 发起 HEAD 请求并返回 HTTP 状态码。
	- 仅用于判断是否明确 404；网络异常/超时等返回 None
	"""
	try:
		req = urllib.request.Request(
			url,
			method='HEAD',
			headers={
				'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
			}
		)
		with urllib.request.urlopen(req, timeout=timeout) as resp:
			return getattr(resp, 'status', None)
	except urllib.error.HTTPError as e:
		return e.code
	except Exception:
		return None


def _build_pbs_media_fallback_urls(orig_url: str) -> List[str]:
	"""
	根据 pbs.twimg.com/media 的 orig URL 构造候选 URL（不做请求）。
	顺序固定：.jpg → large → medium → small
	"""
	try:
		parsed = urllib.parse.urlparse(orig_url)
	except Exception:
		return []

	if parsed.scheme not in ('http', 'https'):
		return []
	if parsed.netloc.lower() != 'pbs.twimg.com':
		return []
	if not parsed.path.startswith('/media/'):
		return []

	# 提取媒体标识符（去掉扩展名）
	# 兼容：/media/<id> 或 /media/<id>.<ext>
	m = re.match(r'^/media/([^/?#]+)$', parsed.path)
	if not m:
		return []
	last = m.group(1)
	identifier = re.sub(r'\.(jpg|jpeg|png|gif|webp)$', '', last, flags=re.IGNORECASE)
	if not identifier:
		return []

	# 1) https://pbs.twimg.com/media/{id}.jpg
	base = f'{parsed.scheme}://{parsed.netloc}/media/{identifier}'
	candidates: List[str] = [base + '.jpg']

	# 2) 维持 format 参数（缺省用 jpg），name 按序替换
	q = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
	fmt = (q.get('format') or ['jpg'])[0] or 'jpg'
	for name in ('large', 'medium', 'small'):
		new_q = dict(q)
		new_q['format'] = [fmt]
		new_q['name'] = [name]
		new_query = urllib.parse.urlencode(new_q, doseq=True)
		candidates.append(urllib.parse.urlunparse((parsed.scheme, parsed.netloc, f'/media/{identifier}', '', new_query, '')))

	return candidates


def _is_pbs_media_orig(url: str) -> bool:
	"""是否为需要处理的 pbs 媒体 orig URL（仅图片）。"""
	try:
		parsed = urllib.parse.urlparse(url)
	except Exception:
		return False
	if parsed.netloc.lower() != 'pbs.twimg.com':
		return False
	if not parsed.path.startswith('/media/'):
		return False
	# 只对 name=orig 生效
	q = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
	return (q.get('name') or [''])[0] == 'orig'


def is_recoverable_tls_error(error_message: str) -> bool:
	"""判断是否是可通过重启 aria2 临时恢复的 TLS 错误。"""
	if not error_message:
		return False

	text = str(error_message)
	lower_text = text.lower()
	if "ssl/tls handshake failure" not in lower_text:
		return False

	# 这些 schannel 错误码在长时间运行后偶发出现，重启 aria2 进程通常可恢复。
	keywords = (
		"目标主要名称不正确",
		"无法连接到本地安全机构",
		"收到的证书已过期",
		"(80090322)",
		"(80090304)",
		"(80090328)",
	)
	return any(k in text for k in keywords)


class Aria2Manager:
	"""管理 aria2c RPC 进程"""
	def __init__(self):
		self.process = None
		self.port = None
		self.api = None
		self._lock = threading.RLock()
		self._last_tls_restart_at = 0.0
		self._tls_restart_cooldown_seconds = 15.0

	def _is_process_alive(self):
		"""检查 aria2c 进程是否仍在运行"""
		return self.process is not None and self.process.poll() is None

	def _is_api_alive(self):
		"""检查 RPC API 是否可用"""
		if not self.api:
			return False
		try:
			self.api.get_global_options()
			return True
		except Exception:
			return False

	def ensure_running(self):
		"""确保 aria2c 与 RPC 均可用，必要时自动重启"""
		with self._lock:
			if self._is_process_alive() and self._is_api_alive():
				return True
		return self.start(force_restart=True)

	def recover_from_tls_error(self, error_message: str = "") -> bool:
		"""遇到可恢复 TLS 错误时，尝试自动重启 aria2 进程。"""
		if not is_recoverable_tls_error(error_message):
			return False

		now = time.time()
		with self._lock:
			# 冷却窗口内不重复重启，避免并发线程反复拉起进程。
			if (now - self._last_tls_restart_at) < self._tls_restart_cooldown_seconds:
				return self._is_process_alive() and self._is_api_alive()
			self._last_tls_restart_at = now

		append_aria2_failure_log(
			"aria2_manager",
			"tls_auto_restart",
			detail=str(error_message or ""),
		)
		logger.warning("检测到 TLS 握手异常，正在自动重启 aria2c...")
		restarted = self.start(force_restart=True)
		if not restarted:
			# 启动失败时放开节流，允许后续请求再次触发恢复。
			with self._lock:
				self._last_tls_restart_at = 0.0
		return restarted

	def find_free_port(self):
		"""查找一个可用的随机端口"""
		with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
			s.bind(('', 0))
			s.listen(1)
			port = s.getsockname()[1]
		return port

	def start(self, force_restart=False):
		"""启动 aria2c RPC 服务"""
		with self._lock:
			if self.process:
				# 已有进程句柄时，优先校验可用性；不可用则重启
				if not force_restart and self._is_process_alive() and self._is_api_alive():
					return True
				self.stop()

			self.port = self.find_free_port()

			try:
				# 加载配置
				config = load_config()
				max_concurrent = config.get('aria2', 'max_concurrent_downloads')
				max_speed = config.get('aria2', 'max_overall_download_limit')
				max_conn = config.get('aria2', 'max_connection_per_server')
				split = config.get('aria2', 'split')
				timeout = config.get('aria2', 'timeout')

				# 构建速度限制字符串
				speed_limit_str = f"{max_speed}M" if int(max_speed) > 0 else "0"

				# 获取资源路径（兼容开发环境和打包后环境）
				if getattr(sys, 'frozen', False):
					# 打包后的环境，资源在 _internal 目录下
					base_path = sys._MEIPASS
				else:
					# 开发环境
					base_path = os.path.dirname(os.path.abspath(__file__))

				bundled_aria2c = os.path.join(base_path, "aria2-1.37.0-win-64bit", "aria2c.exe")

				if os.path.exists(bundled_aria2c):
					aria2c_path = bundled_aria2c
				else:
					return False

				# 启动 aria2c RPC 服务
				cmd = [
					aria2c_path,
					"--enable-rpc=true",
					f"--rpc-listen-port={self.port}",
					"--rpc-listen-all=false",
					"--continue=true",
					f"--max-connection-per-server={max_conn}",
					"--min-split-size=1M",
					f"--split={split}",
					f"--max-concurrent-downloads={max_concurrent}",
					f"--max-overall-download-limit={speed_limit_str}",
					f"--timeout={timeout}",
					"--max-tries=1",
					"--disable-ipv6=true",
					"--quiet=true"
				]

				# 在 Windows 上隐藏控制台窗口
				startupinfo = None
				if sys.platform == 'win32':
					startupinfo = subprocess.STARTUPINFO()
					startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
					startupinfo.wShowWindow = subprocess.SW_HIDE

				self.process = subprocess.Popen(
					cmd,
					stdout=subprocess.DEVNULL,
					stderr=subprocess.DEVNULL,
					startupinfo=startupinfo
				)

				# 创建 aria2p API 实例
				client = aria2p.Client(host="http://127.0.0.1", port=self.port)
				self.api = aria2p.API(client)

				# 等待 aria2c 启动
				max_retries = 10
				for i in range(max_retries):
					time.sleep(0.3)
					try:
						# 测试连接
						self.api.get_global_options()
						logger.info("aria2c RPC 服务已启动，端口: %s", self.port)
						return True
					except Exception:
						continue

				logger.error("aria2c RPC 服务启动超时")
				self.stop()
				return False

			except Exception as e:
				logger.exception("启动 aria2c 失败: %s", e)
				self.stop()
				return False

	def stop(self):
		"""停止 aria2c RPC 服务"""
		with self._lock:
			process = self.process
			api = self.api
			self.process = None
			self.port = None
			self.api = None

		if process:
			try:
				# 尝试通过 API 优雅地关闭
				if api:
					api.client.shutdown()
				time.sleep(0.5)
			except Exception:
				pass

			# 强制终止进程
			if process.poll() is None:
				process.terminate()
				try:
					process.wait(timeout=3)
				except Exception:
					process.kill()

			logger.info("aria2c RPC 服务已停止")

	def add_download(self, url, download_dir, file_name, record_id=""):
		"""添加下载任务

		record_id：可选推文/记录 ID，仅用于失败日志上下文。
		"""
		if not self.ensure_running():
			append_aria2_failure_log(
				"add_download",
				"ensure_running_failed",
				url=str(url or ""),
				download_dir=str(download_dir or ""),
				file_name=str(file_name or ""),
				record_id=str(record_id or ""),
				detail="无法启动 aria2c 或 RPC 不可用",
			)
			return None

		options = None
		final_url = url
		try:
			# 加载配置
			config = load_config()
			max_conn = config.get('aria2', 'max_connection_per_server')
			split = config.get('aria2', 'split')
			timeout = config.get('aria2', 'timeout')
			pbs_retry_enabled = config.getboolean('download', 'pbs_404_retry_enabled', fallback=True)

			# 图片通常只有几百 KB，分片只会增加连接和 TLS 握手，固定单连接
			if os.path.splitext(str(file_name or ''))[1].lower() in ('.jpg', '.jpeg', '.png', '.gif', '.webp'):
				max_conn = "1"
				split = "1"

			options = {
				"dir": download_dir,
				"out": file_name,
				"continue": "true",
				"max-connection-per-server": max_conn,
				"split": split,
				"min-split-size": "1M",
				"timeout": timeout,
				"max-tries": "1"
			}

			# pbs.twimg.com 图片 orig URL 404 时按序重试（串行探测）
			final_url = url
			if pbs_retry_enabled and isinstance(url, str) and _is_pbs_media_orig(url):
				# 只有明确 404 才触发兜底
				status = _head_http_status(url, timeout=2.0)
				if status == 404:
					for candidate in _build_pbs_media_fallback_urls(url):
						c_status = _head_http_status(candidate, timeout=2.0)
						# 仅用明确“非404且可用”的候选（接受 2xx/3xx）
						if c_status is None:
							break
						if c_status == 404:
							continue
						if 200 <= c_status < 400:
							final_url = candidate
							break

			# 使用 API 添加下载
			download = self.api.add_uris([final_url], options=options)
			return download

		except Exception as e:
			logger.warning("添加下载任务失败: %s", e)
			append_aria2_failure_log(
				"add_download",
				"add_uri_exception",
				url=str(final_url or ""),
				download_dir=str(download_dir or ""),
				file_name=str(file_name or ""),
				record_id=str(record_id or ""),
				detail=str(e),
			)
			# 长时间运行后可能出现 RPC 连接失效，尝试自动重连后重试一次
			if options is not None and self.start(force_restart=True):
				try:
					download = self.api.add_uris([final_url], options=options)
					logger.info("aria2 RPC 已恢复，重试入队成功")
					return download
				except Exception as retry_error:
					logger.error("重试添加下载任务失败: %s", retry_error)
					append_aria2_failure_log(
						"add_download",
						"add_uri_retry_failed",
						url=str(final_url or ""),
						download_dir=str(download_dir or ""),
						file_name=str(file_name or ""),
						record_id=str(record_id or ""),
						detail=str(retry_error),
					)
			return None

	def get_download(self, gid):
		"""获取下载状态"""
		if not self.api:
			return None

		try:
			# 直接按 gid 查询，避免每次轮询都拉取全量任务列表
			return self.api.get_download(gid)
		except Exception as e:
			logger.warning("查询下载状态失败: %s", e)
			return None


def apply_global_options(config):
	"""把配置里的并发数和限速应用到运行中的 aria2，不需要重启"""
	manager = global_aria2_manager
	if not manager or not manager.api:
		return
	speed_limit = int(config.get('aria2', 'max_overall_download_limit'))
	try:
		manager.api.set_global_options({
			"max-concurrent-downloads": config.get('aria2', 'max_concurrent_downloads'),
			"max-overall-download-limit": f"{speed_limit}M" if speed_limit > 0 else "0",
		})
	except Exception as e:
		logger.warning("动态修改aria2选项失败: %s", e)


def init_global_aria2_manager():
	"""初始化全局 aria2 管理器"""
	global global_aria2_manager
	if global_aria2_manager is None:
		global_aria2_manager = Aria2Manager()
	if global_aria2_manager.ensure_running():
		return global_aria2_manager
	return None


def shutdown_global_aria2_manager():
	"""关闭全局 aria2 管理器"""
	global global_aria2_manager
	if global_aria2_manager:
		global_aria2_manager.stop()
		global_aria2_manager = None
