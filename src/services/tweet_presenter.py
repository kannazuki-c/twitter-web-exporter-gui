# -*- coding: utf-8 -*-
"""把数据库记录转换为前端需要的结构（时间线的推文、画廊的媒体项）"""

import re

from tweet_utils import (
    extract_author_fields, extract_quoted_author_fields, fix_tweet_url, get_quoted_result,
    iter_tweet_media, parse_twitter_date
)


def full_profile_image_url(url: str) -> str:
    """去掉头像地址的 _normal 后缀，得到完整尺寸（abc_normal.jpg -> abc.jpg）"""
    if not url:
        return url
    return re.sub(r'_normal(\.[a-zA-Z]+)$', r'\1', url)


class TweetPresenter:
    def __init__(self, db, media_index, thumbnails):
        self.db = db
        self.media_index = media_index
        self.thumbnails = thumbnails

    def _split_refs_for_timeline(self, refs) -> tuple:
        """把 MediaRef 列表转换为时间线所需的 (photos, videos, media_paths)"""
        photos = []
        videos = []
        media_paths = []
        index = self.media_index.entries()
        for ref in refs:
            if ref.type == 'photo':
                photos.append({
                    'id': ref.media_id,
                    'original_url': ref.url,
                    'local_url': f'/media/{ref.media_id}'
                })
            else:
                self.thumbnails.maybe_enqueue(ref.media_id)
                videos.append({
                    'id': ref.media_id,
                    'original_url': ref.url,
                    'local_url': f'/media/{ref.media_id}.mp4',
                    'thumbnail_url': self.thumbnails.thumbnail_url(ref.media_id),
                    'thumbnail_fallback_url': f'/media/{ref.thumb_id}.jpg' if ref.thumb_id else ''
                })
            if ref.media_id in index:
                media_paths.append(index[ref.media_id])
        return photos, videos, media_paths

    def _extract_quoted_tweet(self, tweet: dict, quoted_refs: list):
        """提取引用推文信息，没有引用时返回 None

        Args:
            tweet: 原始推文数据
            quoted_refs: 引用推文的媒体（iter_tweet_media 中 is_quoted 的部分）
        """
        # 检查 quoted_status 字段（只是ID）
        quoted_status_id = tweet.get('quoted_status')
        if not quoted_status_id:
            return None

        # 从 metadata.quoted_status_result.result 获取完整数据
        quoted_result = get_quoted_result(tweet)
        if not quoted_result:
            # 没有完整数据，只返回 ID
            return {
                'id': quoted_status_id,
                'has_full_data': False
            }

        author = extract_quoted_author_fields(tweet)
        legacy = quoted_result.get('legacy', {})
        photos, videos, media_paths = self._split_refs_for_timeline(quoted_refs)

        # 检查是否有嵌套引用（第二层只有ID）
        nested_quoted_id = None
        nested_quoted_ref = quoted_result.get('quotedRefResult', {}).get('result', {})
        if nested_quoted_ref:
            nested_quoted_id = nested_quoted_ref.get('rest_id')
        # 也检查 legacy 中的 quoted_status_id_str
        if not nested_quoted_id:
            nested_quoted_id = legacy.get('quoted_status_id_str')

        return {
            'id': quoted_result.get('rest_id', quoted_status_id),
            'has_full_data': True,
            'full_text': legacy.get('full_text', ''),
            'name': author['name'],
            'screen_name': author['screen_name'],
            'user_id': author['user_id'],
            'profile_image_url': full_profile_image_url(author['profile_image_url']),
            'photos': photos,
            'videos': videos,
            'media_count': len(photos) + len(videos),
            'media_paths': media_paths,
            'url': f"https://twitter.com/{author['screen_name']}/status/{quoted_result.get('rest_id', quoted_status_id)}",
            'nested_quoted_id': nested_quoted_id  # 嵌套引用的ID（如果有）
        }

    def tweet(self, tweet: dict, tags: list = None) -> dict:
        """时间线上的一条推文"""
        refs = list(iter_tweet_media(tweet))
        photos, videos, media_paths = self._split_refs_for_timeline([r for r in refs if not r.is_quoted])

        # 提取引用推文信息
        quoted_tweet = self._extract_quoted_tweet(tweet, [r for r in refs if r.is_quoted])

        # 如果有引用推文，将其媒体路径也加入到 media_paths 中
        if quoted_tweet and quoted_tweet.get('has_full_data'):
            media_paths.extend(quoted_tweet.get('media_paths', []))

        # 作者字段（部分历史数据可能为 None，但 metadata.core 内仍存在）
        author = extract_author_fields(tweet)
        screen_name = author.get('screen_name', '')

        if tags is None:
            tags = self.db.get_tags_for_tweets([tweet.get('id', '')]).get(tweet.get('id', ''), [])

        result = {
            'id': tweet.get('id', ''),
            'doc_id': tweet.get('doc_id', ''),
            'created_at_ts': parse_twitter_date(tweet.get('created_at', '')),
            'bookmarked_at': tweet.get('bookmarked_at'),
            'full_text': tweet.get('full_text', ''),
            'name': author.get('name', ''),
            'screen_name': screen_name,
            'user_id': author.get('user_id', ''),
            'profile_image_url': full_profile_image_url(author.get('profile_image_url', '')),
            'views_count': tweet.get('views_count', 0),
            'favorite_count': tweet.get('favorite_count', 0),
            'retweet_count': tweet.get('retweet_count', 0),
            'bookmark_count': tweet.get('bookmark_count', 0),
            'url': fix_tweet_url(tweet.get('url', ''), screen_name, tweet.get('id', '') or ''),
            'photos': photos,
            'videos': videos,
            'media_count': len(photos) + len(videos),
            'media_paths': media_paths,
            'tags': tags
        }

        # 添加引用推文信息
        if quoted_tweet:
            result['quoted_tweet'] = quoted_tweet

        return result

    def tweets(self, tweets: list) -> list:
        """批量转换，标签一次查完"""
        tags = self.db.get_tags_for_tweets([tweet.get('id', '') for tweet in tweets])
        return [self.tweet(tweet, tags.get(tweet.get('id', ''), [])) for tweet in tweets]

    def gallery_items(self, rows: list) -> list:
        """一页画廊媒体，附带所属推文的正文。引用推文的媒体用被引用推文的正文"""
        texts = self.db.get_full_texts([row['doc_id'] for row in rows])
        quoted_ids = list({row['doc_id'] for row in rows if row['is_quoted']})
        quoted_texts = {
            record['doc_id']: (get_quoted_result(record).get('legacy') or {}).get('full_text', '')
            for record in self.db.get_by_doc_ids(quoted_ids)
        }
        return [{
            **self.gallery_item(row),
            'full_text': (quoted_texts if row['is_quoted'] else texts).get(row['doc_id'], ''),
        } for row in rows]

    def gallery_item(self, row: dict) -> dict:
        """画廊的媒体项（row 是 media 表的一行）"""
        media_id = row['media_id']
        source = {
            'tweet_id': row['source_tweet_id'] or '',
            'tweet_url': row['source_url'] or '',
            'screen_name': row['author_screen_name'],
            'name': row['author_name'],
            'user_id': row['author_user_id'],
            'created_at_ts': row['source_created_ts'],
        }
        if row['type'] == 'photo':
            item = {
                'id': media_id,
                'type': 'photo',
                'local_url': f'/media/{media_id}',
                'thumbnail_url': f'/media/{media_id}',
                **source
            }
            if row['width'] and row['height']:
                item['width'] = row['width']
                item['height'] = row['height']
            return item

        self.thumbnails.maybe_enqueue(media_id)
        return {
            'id': media_id,
            'type': 'video',
            'local_url': f'/media/{media_id}.mp4',
            'thumbnail_url': self.thumbnails.thumbnail_url(media_id),
            'thumbnail_fallback_url': f"/media/{row['thumb_id']}.jpg" if row['thumb_id'] else '',
            'width': row['width'],
            'height': row['height'],
            **source
        }
