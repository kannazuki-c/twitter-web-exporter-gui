"""媒体提取、作者字段、日期解析"""
import os

import pytest

from tweet_utils import (
    build_media_index, build_media_source_info, extract_author_fields, fix_tweet_url, is_downloaded_file,
    iter_tweet_media, parse_twitter_date
)

GIF_TWEET = {
    'id': 'g1', 'media': [
        {'type': 'video', 'original': 'https://video.twimg.com/tweet_video/GxAbCdEfGhIjKlM.mp4',
         'thumbnail': 'https://pbs.twimg.com/tweet_video_thumb/GxAbCdEfGhIjKlM?format=jpg&name=thumb'},
        {'type': 'animated_gif', 'original': 'https://video.twimg.com/tweet_video/GyZZZ.mp4'},
        {'type': 'photo', 'original': 'https://pbs.twimg.com/media/ABCDEFGHIJKLMNO?format=jpg&name=orig'},
        {'type': 'video',
         'original': 'https://video.twimg.com/ext_tw_video/1/pu/vid/avc1/720x1280/AbCdEfGhIjKlMnOp.mp4?tag=12'},
    ],
    'metadata': {'quoted_status_result': {'result': {'rest_id': 'q1', 'legacy': {'extended_entities': {'media': [
        {'type': 'animated_gif', 'media_url_https': 'https://pbs.twimg.com/tweet_video_thumb/GqQqQ.jpg',
         'video_info': {'variants': [
             {'bitrate': 0, 'content_type': 'video/mp4', 'url': 'https://video.twimg.com/tweet_video/GqQqQ.mp4'}
         ]}},
    ]}}}}}
}


def test_gif_and_url_variants():
    refs = list(iter_tweet_media(GIF_TWEET))
    assert [(r.media_id, r.type, r.is_quoted) for r in refs] == [
        ('GxAbCdEfGhIjKlM', 'video', False), ('GyZZZ', 'video', False), ('ABCDEFGHIJKLMNO', 'photo', False),
        ('AbCdEfGhIjKlMnOp', 'video', False), ('GqQqQ', 'video', True)]
    assert refs[-1].tweet_id == 'q1' and refs[-1].file_name == 'GqQqQ.mp4'


def test_include_quoted_false():
    assert all(not r.is_quoted for r in iter_tweet_media(GIF_TWEET, include_quoted=False))


def test_unparseable_urls_are_reported():
    errors = []
    tweet = {'id': '1', 'media': [{'type': 'photo', 'original': 'https://example.com/x.jpg'}]}
    assert list(iter_tweet_media(tweet, errors=errors)) == []
    assert errors == ['https://example.com/x.jpg']


def test_positions_are_sequential():
    assert [r.position for r in iter_tweet_media(GIF_TWEET)] == [0, 1, 2, 3, 4]


def test_author_fallback_to_metadata():
    tweet = {'name': None, 'screen_name': None, 'metadata': {'core': {'user_results': {'result': {
        'rest_id': '42', 'core': {'name': 'N', 'screen_name': 'sn'}, 'avatar': {'image_url': 'u'}}}}}}
    assert extract_author_fields(tweet) == {
        'name': 'N', 'screen_name': 'sn', 'profile_image_url': 'u', 'user_id': '42'}


@pytest.mark.parametrize('text, expected', [
    ('2023-06-20 21:20:39 +08:00', 1687267239000),
    ('Sun Jun 09 21:43:26 +0000 2024', 1717969406000),
    ('', 0),
    ('不是日期', 0),
    (None, 0),
    (12345, 0),
])
def test_parse_twitter_date(text, expected):
    assert parse_twitter_date(text) == expected


@pytest.mark.parametrize('url, expected', [
    ('', 'https://twitter.com/sn/status/1'),
    ('https://twitter.com/undefined/status/1', 'https://twitter.com/sn/status/1'),
    ('https://x.com/undefined/status/1', 'https://twitter.com/sn/status/1'),
    ('https://x.com/real/status/1', 'https://x.com/real/status/1'),
])
def test_fix_tweet_url(url, expected):
    assert fix_tweet_url(url, 'sn', '1') == expected


def test_source_info_for_main_and_quoted_tweet():
    tweet = {'id': '1', 'url': '', 'name': 'A', 'screen_name': 'a', 'user_id': '9', 'profile_image_url': 'p',
             'created_at': '2023-06-20 21:20:39 +08:00',
             'metadata': {'quoted_status_result': {'result': {
                 'rest_id': '2',
                 'legacy': {'created_at': 'Sun Jun 09 21:43:26 +0000 2024'},
                 'core': {'user_results': {'result': {'rest_id': '8', 'core': {'name': 'B', 'screen_name': 'b'}}}},
             }}}}
    assert build_media_source_info(tweet, False) == {
        'tweet_id': '1', 'tweet_url': 'https://twitter.com/a/status/1', 'screen_name': 'a', 'name': 'A',
        'user_id': '9', 'created_at_ts': 1687267239000}
    assert build_media_source_info(tweet, True) == {
        'tweet_id': '2', 'tweet_url': 'https://twitter.com/b/status/2', 'screen_name': 'b', 'name': 'B',
        'user_id': '8', 'created_at_ts': 1717969406000}


def test_build_media_index_keeps_first_and_skips_other_extensions(tmp_path):
    (tmp_path / 'a').mkdir()
    (tmp_path / 'a' / 'x.jpg').write_bytes(b'1')
    (tmp_path / 'a' / 'y.txt').write_bytes(b'1')
    (tmp_path / 'a' / 'z.mp4.aria2').write_bytes(b'1')
    index = build_media_index(str(tmp_path))
    assert set(index) == {'x'}


@pytest.mark.parametrize('name, size, media_type, expected', [
    ('a.jpg', 10, 'photo', True),
    ('a.jpg', 0, 'photo', False),
    ('a.mp4', 10, 'photo', False),
    ('a.mp4', 2048, 'video', True),
    ('a.mp4', 1024, 'video', False),
    ('a.webm', 2048, 'video', False),
    ('a.mp4.aria2', 2048, 'video', False),
])
def test_is_downloaded_file(tmp_path, name, size, media_type, expected):
    path = tmp_path / name
    path.write_bytes(b'x' * size)
    assert is_downloaded_file(str(path), media_type) is expected


def test_is_downloaded_file_missing(tmp_path):
    assert is_downloaded_file(os.path.join(str(tmp_path), 'nope.jpg'), 'photo') is False
    assert is_downloaded_file('', 'photo') is False
