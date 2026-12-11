# -*- coding: utf-8 -*-
"""
推文数据解析的公共工具（唯一来源）

“从推文里取出哪些媒体、媒体 ID 是什么、本地文件算不算已下载”只在这里实现，
Web 端、桌面端、数据库 media 表都基于这里的结果，避免多份实现互相不一致。
"""

import os
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Iterator, Optional

# 媒体提取规则的版本号：修改 iter_tweet_media 的结果（新增类型、改 ID 规则等）时 +1，
# 数据库会据此重建 media 表
MEDIA_EXTRACTOR_VERSION = 2

IMAGE_EXTS = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}
VIDEO_EXTS = {'.mp4', '.webm', '.mov'}
MEDIA_EXTS = IMAGE_EXTS | VIDEO_EXTS

# pbs.twimg.com/media/<id>[.ext][?query]
_PHOTO_ID_RE = re.compile(r"/media/([A-Za-z0-9_-]+)")
# 普通视频：video.twimg.com/(ext_tw_video|amplify_video)/.../vid/.../<id>.mp4
# GIF：video.twimg.com/tweet_video/<id>.mp4
_VIDEO_ID_RE = re.compile(r"(?:vid/[A-Za-z0-9_/-]+/|tweet_video/)([A-Za-z0-9_-]+)\.mp4")
# 视频封面图里的媒体 ID（仅 pbs.twimg.com/media/ 形式可用作本地兜底封面）
_THUMB_ID_RE = re.compile(r"media/([A-Za-z0-9_-]+)")

_VIDEO_TYPES = ('video', 'animated_gif')
_DEFAULT_VIDEO_SIZE = (1920, 1080)


@dataclass
class MediaRef:
    """推文中的一个媒体"""
    media_id: str
    type: str  # 'photo' | 'video'（GIF 也归为 video）
    url: str  # 下载地址
    tweet_id: str  # 媒体所属推文（引用推文时为被引用推文的 ID）
    is_quoted: bool = False
    thumb_id: str = ''  # 视频封面的媒体 ID
    width: int = 0  # 照片无尺寸信息时为 0；视频总有值（缺失时为默认 1920x1080）
    height: int = 0
    position: int = 0  # 在所在推文媒体中的顺序（主推文在前，引用推文在后）

    @property
    def file_name(self) -> str:
        return self.media_id + ('.jpg' if self.type == 'photo' else '.mp4')

    def to_download_task(self, record_id: str) -> dict:
        """转换为 aria2 下载任务（record_id 为数据库里那条推文的 ID）"""
        return {
            'url': self.url,
            'file_name': self.file_name,
            'idr': self.media_id,
            'file_type': self.type,
            'record_id': record_id,
        }


def extract_photo_id(url: str) -> str:
    match = _PHOTO_ID_RE.search(url or '')
    return match.group(1) if match else ''


def extract_video_id(url: str) -> str:
    match = _VIDEO_ID_RE.search(url or '')
    return match.group(1) if match else ''


def extract_thumb_id(url: str) -> str:
    match = _THUMB_ID_RE.search(url or '')
    return match.group(1) if match else ''


def _best_mp4_url(legacy_media: dict) -> str:
    variants = (legacy_media.get('video_info') or {}).get('variants') or []
    mp4_variants = [v for v in variants if v.get('content_type') == 'video/mp4']
    if not mp4_variants:
        return ''
    best = max(mp4_variants, key=lambda v: v.get('bitrate', 0) or 0)
    return best.get('url', '') or ''


def _legacy_entities_media(legacy: dict) -> list:
    entities = legacy.get('extended_entities') or legacy.get('entities') or {}
    return entities.get('media') or []


def _size_from_legacy(legacy_media: Optional[dict], is_video: bool) -> tuple:
    """从 legacy 媒体结构取尺寸；视频缺失时按宽高比推算，再不行用默认值"""
    width, height = 0, 0
    if legacy_media:
        info = legacy_media.get('original_info') or {}
        if info.get('width') and info.get('height'):
            width, height = int(info['width']), int(info['height'])
        elif is_video:
            aspect = (legacy_media.get('video_info') or {}).get('aspect_ratio') or []
            if len(aspect) == 2 and aspect[0] > 0 and aspect[1] > 0:
                if aspect[0] >= aspect[1]:
                    width, height = 1920, int(1920 * aspect[1] / aspect[0])
                else:
                    width, height = int(1920 * aspect[0] / aspect[1]), 1920
    if is_video and not (width and height):
        width, height = _DEFAULT_VIDEO_SIZE
    return width, height


def _ref_from_legacy_media(legacy_media: dict, tweet_id: str, is_quoted: bool, errors: Optional[list]) -> Optional[MediaRef]:
    media_type = legacy_media.get('type')
    if media_type == 'photo':
        media_url = legacy_media.get('media_url_https', '') or ''
        media_id = extract_photo_id(media_url)
        if not media_id:
            if errors is not None and media_url:
                errors.append(media_url)
            return None
        width, height = _size_from_legacy(legacy_media, is_video=False)
        return MediaRef(media_id, 'photo', f"{media_url}?format=jpg&name=orig", tweet_id, is_quoted,
                        width=width, height=height)
    if media_type in _VIDEO_TYPES:
        url = _best_mp4_url(legacy_media)
        media_id = extract_video_id(url)
        if not media_id:
            if errors is not None and url:
                errors.append(url)
            return None
        width, height = _size_from_legacy(legacy_media, is_video=True)
        return MediaRef(media_id, 'video', url, tweet_id, is_quoted,
                        thumb_id=extract_thumb_id(legacy_media.get('media_url_https', '')),
                        width=width, height=height)
    return None


def get_quoted_result(tweet: dict) -> dict:
    metadata = tweet.get('metadata') or {}
    return (metadata.get('quoted_status_result') or {}).get('result') or {}


def iter_tweet_media(tweet: dict, include_quoted: bool = True, errors: Optional[list] = None) -> Iterator[MediaRef]:
    """依次产出推文的全部媒体：先主推文（twegui 的 media 列表），再引用推文（legacy 结构）。

    :param errors: 传入列表时，无法解析出媒体 ID 的 URL 会被追加进去
    """
    tweet_id = str(tweet.get('id', '') or '')

    # 主推文的原始 legacy 媒体，用于补充尺寸信息
    main_legacy = (tweet.get('metadata') or {}).get('legacy') or {}
    raw_by_id = {}
    for raw in _legacy_entities_media(main_legacy):
        if raw.get('type') == 'photo':
            key = extract_photo_id(raw.get('media_url_https', ''))
        elif raw.get('type') in _VIDEO_TYPES:
            key = extract_video_id(_best_mp4_url(raw))
        else:
            key = ''
        if key and key not in raw_by_id:
            raw_by_id[key] = raw

    position = 0
    for media in tweet.get('media') or []:
        media_type = media.get('type')
        url = media.get('original', '') or ''
        if media_type == 'photo':
            media_id = extract_photo_id(url)
            if not media_id:
                if errors is not None and url:
                    errors.append(url)
                continue
            width, height = _size_from_legacy(raw_by_id.get(media_id), is_video=False)
            ref = MediaRef(media_id, 'photo', url, tweet_id, False, width=width, height=height)
        elif media_type in _VIDEO_TYPES:
            media_id = extract_video_id(url)
            if not media_id:
                if errors is not None and url:
                    errors.append(url)
                continue
            width, height = _size_from_legacy(raw_by_id.get(media_id), is_video=True)
            ref = MediaRef(media_id, 'video', url, tweet_id, False,
                           thumb_id=extract_thumb_id(media.get('thumbnail', '')),
                           width=width, height=height)
        else:
            continue
        ref.position = position
        position += 1
        yield ref

    if not include_quoted:
        return

    quoted_result = get_quoted_result(tweet)
    quoted_legacy = quoted_result.get('legacy') or {}
    if not quoted_legacy:
        return
    quoted_id = str(quoted_result.get('rest_id') or quoted_legacy.get('id_str') or '')
    for raw in _legacy_entities_media(quoted_legacy):
        ref = _ref_from_legacy_media(raw, quoted_id, True, errors)
        if ref is None:
            continue
        ref.position = position
        position += 1
        yield ref


def _norm_text(value) -> str:
    if value is None:
        return ''
    return value if isinstance(value, str) else str(value)


def extract_user_fields(user_result: dict) -> dict:
    """从 GraphQL 的 user_results.result 取作者字段（兼容新版 core/avatar 与旧版 legacy 结构）"""
    user_result = user_result or {}
    user_core = user_result.get('core') or {}
    user_legacy = user_result.get('legacy') or {}
    user_avatar = user_result.get('avatar') or {}
    return {
        'name': _norm_text(user_core.get('name') or user_legacy.get('name') or ''),
        'screen_name': _norm_text(user_core.get('screen_name') or user_legacy.get('screen_name') or ''),
        'profile_image_url': _norm_text(
            user_avatar.get('image_url')
            or user_legacy.get('profile_image_url_https')
            or user_legacy.get('profile_image_url')
            or ''
        ),
        'user_id': _norm_text(user_result.get('rest_id') or user_legacy.get('id_str') or ''),
    }


def extract_author_fields(tweet: dict) -> dict:
    """
    从推文数据中提取作者字段（兼容旧数据/缺失字段情况）
    优先使用顶层字段；若为空/None，则从 metadata.core.user_results.result 中回退提取。
    """
    top = {
        'name': _norm_text(tweet.get('name', '')),
        'screen_name': _norm_text(tweet.get('screen_name', '')),
        'profile_image_url': _norm_text(tweet.get('profile_image_url', '')),
        'user_id': _norm_text(tweet.get('user_id', '')),
    }
    if all(top.values()):
        return top

    metadata = tweet.get('metadata') or {}
    user_result = ((metadata.get('core') or {}).get('user_results') or {}).get('result') or {}
    fallback = extract_user_fields(user_result)
    return {key: top[key] or fallback[key] for key in top}


def extract_quoted_author_fields(tweet: dict) -> dict:
    """被引用推文的作者字段"""
    quoted_result = get_quoted_result(tweet)
    user_result = ((quoted_result.get('core') or {}).get('user_results') or {}).get('result') or {}
    return extract_user_fields(user_result)


def parse_twitter_date(date_str: str) -> int:
    """把日期字符串转换为毫秒时间戳，解析失败返回 0。

    支持数据库存储格式 "2023-06-20 21:20:39 +08:00" 和 Twitter 原始格式 "Sun Jun 09 21:43:26 +0000 2024"。
    """
    if not date_str or not isinstance(date_str, str):
        return 0
    for fmt in ('%Y-%m-%d %H:%M:%S %z', '%a %b %d %H:%M:%S %z %Y'):
        try:
            return int(datetime.strptime(date_str, fmt).timestamp() * 1000)
        except ValueError:
            continue
    return 0


def fix_tweet_url(url: str, screen_name: str, tweet_id: str) -> str:
    """修复部分历史数据里 url 为空或带 undefined 的问题"""
    url = url or ''
    if (not url or 'twitter.com/undefined/' in url or 'x.com/undefined/' in url) and screen_name and tweet_id:
        return f"https://twitter.com/{screen_name}/status/{tweet_id}"
    return url


def build_media_source_info(tweet: dict, is_quoted: bool) -> dict:
    """媒体所属推文的信息（主推文或被引用推文），写入 media 表后画廊不再需要解析原始 JSON"""
    if is_quoted:
        quoted_result = get_quoted_result(tweet)
        author = extract_quoted_author_fields(tweet)
        quoted_id = str(quoted_result.get('rest_id') or '')
        return {
            'tweet_id': quoted_id,
            'tweet_url': f"https://twitter.com/{author['screen_name']}/status/{quoted_id}",
            'screen_name': author['screen_name'],
            'name': author['name'],
            'user_id': author['user_id'],
            'created_at_ts': parse_twitter_date((quoted_result.get('legacy') or {}).get('created_at', '')),
        }

    author = extract_author_fields(tweet)
    tweet_id = tweet.get('id', '')
    return {
        'tweet_id': tweet_id,
        'tweet_url': fix_tweet_url(tweet.get('url', ''), author.get('screen_name', ''), tweet_id),
        'screen_name': author.get('screen_name', ''),
        'name': author.get('name', ''),
        'user_id': author.get('user_id', ''),
        'created_at_ts': parse_twitter_date(tweet.get('created_at', '')),
    }


def build_media_index(root: str, should_stop: Optional[Callable[[], bool]] = None) -> dict:
    """扫描媒体目录，返回 {主文件名: 完整路径}；同名文件保留最先遇到的一个

    :param should_stop: 每进入一个子目录检查一次，返回 True 时提前结束（结果不完整）
    """
    index = {}
    if not root or not os.path.exists(root):
        return index
    for dir_path, _dirs, files in os.walk(root):
        if should_stop is not None and should_stop():
            return index
        for name in files:
            stem, ext = os.path.splitext(name)
            if ext.lower() in MEDIA_EXTS and stem not in index:
                index[stem] = os.path.join(dir_path, name)
    return index


def is_downloaded_file(file_path: str, media_type: str) -> bool:
    """本地文件是否算作“已下载”：存在、非空、后缀与类型匹配（视频需大于 1KB）。

    只做轻量检查，不调用 ffprobe；可播放性由完整性检查和下载完成校验负责。
    """
    if not file_path:
        return False
    lower = file_path.lower()
    if lower.endswith('.aria2') or lower.endswith('.aira2'):
        return False
    try:
        if not os.path.isfile(file_path):
            return False
        size = os.path.getsize(file_path)
    except OSError:
        return False
    if size <= 0:
        return False
    ext = os.path.splitext(file_path)[1].lower()
    media_type = (media_type or '').lower()
    if media_type == 'photo':
        return ext in IMAGE_EXTS
    if media_type == 'video':
        return ext == '.mp4' and size > 1024
    return True
