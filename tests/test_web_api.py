"""Web 接口：列表、画廊、缓存失效、下载任务、作者、标签、仪表盘"""
import os

import pytest

from downloader import get_download_path
from tweet_utils import iter_tweet_media


@pytest.fixture
def api(make_server, client_for, db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    srv = make_server(allow_delete=True)
    return srv, client_for(srv)


def _with_media(records):
    return next(r for r in records if list(iter_tweet_media(r)))


def test_tweets_pagination(api, records):
    _, client = api
    body = client.get('/api/tweets?per_page=2&page=2').get_json()
    assert len(body['tweets']) == 2
    assert body['total'] == len(records) and body['has_prev']
    assert body['total_pages'] == (len(records) + 1) // 2


def test_invalid_paging_values_do_not_fail(api):
    _, client = api
    assert client.get('/api/tweets?page=0&per_page=0').status_code == 200
    assert client.get('/api/media?page=-1&per_page=-5').status_code == 200


def test_tweet_payload_has_no_raw_json(api, records):
    _, client = api
    tweet = client.get(f"/api/tweet/{records[0]['id']}").get_json()
    assert 'raw' not in tweet and 'metadata' not in tweet
    assert tweet['bookmarked_at'] > 0 and tweet['tags'] == []


def test_raw_endpoint_returns_json_text(api, records):
    _, client = api
    assert client.get(f"/api/tweet/{records[0]['id']}/raw").get_json()['id'] == records[0]['id']


def test_gallery_item_fields(api, records):
    _, client = api
    target = _with_media(records)
    body = client.get('/api/media?per_page=500').get_json()
    item = next(m for m in body['media'] if m['id'] == next(iter_tweet_media(target)).media_id)
    assert item['tweet_url'] and item['screen_name']
    assert item['local_url'].startswith('/media/')


def test_direct_db_writes_are_visible_immediately(make_server, client_for, db_pair, records):
    """绕过 Web 直接写库（桌面端导入 JSON、删除）后，接口立即可见"""
    db, deleted_db = db_pair
    db.insert_multiple(records[:-2])
    client = client_for(make_server())

    before = client.get('/api/media?per_page=500').get_json()['total']
    db.insert_multiple(records[-2:])
    after = client.get('/api/media?per_page=500').get_json()['total']
    assert after > before

    victim = _with_media(records)['id']
    deleted_db.insert(db.get_by_id(victim))
    records_in_gallery = {m['tweet_id'] for m in client.get('/api/media?per_page=500').get_json()['media']}
    assert victim not in records_in_gallery
    assert client.get(f'/api/tweet/{victim}').status_code == 404


def test_download_tasks_shrink_when_file_appears(api, workdir):
    _, client = api
    tasks = client.get('/api/download/tasks').get_json()
    count = tasks['photo_count'] + tasks['video_count']
    first = (tasks['photo_tasks'] + tasks['video_tasks'])[0]

    with open(workdir / 'downloads' / first['file_name'], 'wb') as f:
        f.write(b'x' * 4096)

    tasks = client.get('/api/download/tasks').get_json()
    assert tasks['photo_count'] + tasks['video_count'] == count - 1


def test_undownloaded_filter(api, db_pair, workdir):
    _, client = api
    tasks = client.get('/api/download/tasks').get_json()
    all_tweets = client.get('/api/tweets?has_undownloaded_media=1&per_page=200').get_json()
    # 同一媒体出现在多条推文里时下载任务只有一个，所以这里按推文统计
    assert all_tweets['total'] == len({row['record_id'] for row in db_pair[0].iter_media()})

    for task in tasks['photo_tasks'] + tasks['video_tasks']:
        with open(workdir / 'downloads' / task['file_name'], 'wb') as f:
            f.write(b'x' * 4096)
    client.post('/api/refresh_cache')

    assert client.get('/api/tweets?has_undownloaded_media=1').get_json()['total'] == 0
    assert client.get('/api/media?has_undownloaded_media=1').get_json()['total'] == 0


def test_delete_moves_tweet_to_deleted_db(api, records, db_pair):
    _, client = api
    db, deleted_db = db_pair
    tweet_id = records[0]['id']

    assert client.delete(f'/api/tweet/{tweet_id}').get_json()['success']

    assert db.get_by_id(tweet_id) is None and deleted_db.get_by_id(tweet_id) is not None
    assert client.get(f'/api/tweet/{tweet_id}').status_code == 404


def test_delete_permanently_with_media(api, records, db_pair, workdir):
    srv, client = api
    target = _with_media(records)
    ref = next(iter_tweet_media(target))
    path = workdir / 'downloads' / ref.file_name
    path.write_bytes(b'x' * 4096)
    srv.media_index.refresh()

    body = client.delete(f"/api/tweet/{target['id']}?type=permanent&delete_media=1").get_json()

    assert body['deleted_media_count'] >= 1 and not path.exists()
    db, deleted_db = db_pair
    assert db.get_by_id(target['id']) is None and deleted_db.get_by_id(target['id']) is None
    assert srv.media_index.find(ref.media_id) is None


def test_delete_needs_allow_delete(make_server, client_for, db_pair, records):
    db_pair[0].insert_multiple(records)
    client = client_for(make_server(allow_delete=False))
    assert client.delete(f"/api/tweet/{records[0]['id']}").status_code == 403


def test_clear_quote(api, records, db_pair):
    _, client = api
    quoted = next(r for r in records if r.get('quoted_status') and
                  any(ref.is_quoted for ref in iter_tweet_media(r)))

    assert client.post(f"/api/tweet/{quoted['id']}/clear_quote").get_json()['success']

    assert not [row for row in db_pair[0].iter_media() if row['record_id'] == quoted['id'] and row['is_quoted']]
    assert 'quoted_tweet' not in client.get(f"/api/tweet/{quoted['id']}").get_json()


def test_locate(api, records):
    _, client = api
    # 最早插入的推文排在最后
    body = client.get(f"/api/tweet/{records[0]['id']}/locate?per_page=1").get_json()
    assert body['position'] == len(records) and body['page'] == len(records)
    assert client.get('/api/tweet/nope/locate').status_code == 404


def test_serve_media_blocks_traversal_and_partial_files(api, workdir):
    _, client = api
    (workdir / 'downloads' / 'real.jpg').write_bytes(b'x')
    client.post('/api/refresh_cache')
    assert client.get('/media/real').status_code == 200
    assert client.get('/media/unknown').status_code == 404
    assert client.get('/media/..%2f..%2ftwegui_conf.ini').status_code == 404


def test_res_blocks_traversal(api):
    _, client = api
    assert client.get('/res/default_profile.png').status_code == 200
    assert client.get('/res/..%2findex.html').status_code == 404
    assert client.get('/res/vendor/../../index.html').status_code == 404


def test_res_serves_js_with_module_compatible_type(api):
    _, client = api
    assert client.get('/res/js/app.js').mimetype == 'text/javascript'


# ---- 作者 ----

def test_authors_endpoint(api, records):
    _, client = api
    body = client.get('/api/authors').get_json()
    assert body['total'] >= 1
    assert sum(author['tweet_count'] for author in body['authors']) == len(records)
    first = body['authors'][0]
    assert first['screen_name'] and first['media_count'] >= 0
    assert '_normal' not in (first['profile_image_url'] or '')


def test_authors_sort_and_search(api):
    _, client = api
    by_media = client.get('/api/authors?sort=media').get_json()['authors']
    assert by_media == sorted(by_media, key=lambda a: -a['media_count'])
    name = by_media[0]['screen_name']
    assert client.get(f'/api/authors?q={name[:3]}').get_json()['total'] >= 1
    assert client.get('/api/authors?q=不存在的作者').get_json()['total'] == 0


# ---- 标签 ----

def test_tag_endpoints(api, records):
    _, client = api
    tweet_id = _with_media(records)['id']

    tag = client.post('/api/tags', json={'name': '  收藏  '}).get_json()['tag']
    assert tag['name'] == '收藏'

    body = client.post(f'/api/tweet/{tweet_id}/tags', json={'tag_id': tag['id']}).get_json()
    assert [t['name'] for t in body['tags']] == ['收藏']
    assert client.get(f'/api/tweet/{tweet_id}').get_json()['tags'][0]['id'] == tag['id']
    assert client.get('/api/tags').get_json()['tags'][0]['tweet_count'] == 1

    listed = client.get(f"/api/tweets?tag={tag['id']}").get_json()
    assert [t['id'] for t in listed['tweets']] == [tweet_id]
    assert listed['tweets'][0]['tags'][0]['name'] == '收藏'
    assert client.get(f"/api/media?tag={tag['id']}").get_json()['total'] >= 1

    assert client.put(f"/api/tags/{tag['id']}", json={'name': '精选'}).get_json()['success']
    assert client.delete(f"/api/tweet/{tweet_id}/tags/{tag['id']}").get_json()['tags'] == []
    assert client.delete(f"/api/tags/{tag['id']}").get_json()['success']
    assert client.get('/api/tags').get_json()['tags'] == []


def test_adding_tag_by_name_creates_it(api, records):
    _, client = api
    tweet_id = records[0]['id']
    body = client.post(f'/api/tweet/{tweet_id}/tags', json={'name': '新标签'}).get_json()
    assert body['tags'][0]['name'] == '新标签'


@pytest.mark.parametrize('name', ['', '   ', 'x' * 51, None])
def test_invalid_tag_names(api, name):
    _, client = api
    assert client.post('/api/tags', json={'name': name}).status_code == 400


def test_tag_errors(api, records):
    _, client = api
    tweet_id = records[0]['id']
    assert client.post('/api/tweet/nope/tags', json={'name': 'x'}).status_code == 404
    assert client.post(f'/api/tweet/{tweet_id}/tags', json={'tag_id': 999}).status_code == 404
    assert client.post(f'/api/tweet/{tweet_id}/tags', json={'tag_id': 'x'}).status_code == 404
    assert client.delete('/api/tags/999').status_code == 404
    first = client.post('/api/tags', json={'name': 'a'}).get_json()['tag']
    client.post('/api/tags', json={'name': 'b'})
    assert client.put(f"/api/tags/{first['id']}", json={'name': 'B'}).status_code == 409


# ---- 仪表盘 ----

def test_dashboard(api, records, workdir):
    _, client = api
    tasks = client.get('/api/download/tasks').get_json()
    (workdir / 'downloads' / 'a.jpg').write_bytes(b'x' * 100)

    body = client.get('/api/dashboard').get_json()

    assert body['tweets'] == len(records)
    assert body['undownloaded_photos'] == tasks['photo_count']
    assert body['undownloaded_videos'] == tasks['video_count']
    assert body['disk_usage'] == {'files': 1, 'bytes': 100}
    assert body['database_size'] > 0 and body['last_backup_at'] == 0


# ---- 下载目录 ----

def test_download_path_does_not_depend_on_language():
    from i18n import set_language

    set_language('en')
    english = get_download_path('base', 'photo', '1')
    set_language('zh-CN')
    chinese = get_download_path('base', 'photo', '1')
    assert english == chinese
    assert os.path.dirname(get_download_path('base', 'photo', '1')) == get_download_path('base', 'video', '1')


def test_gallery_items_include_tweet_text(make_server, client_for, db_pair):
    db, _ = db_pair
    db.insert_multiple([
        {
            'id': '1', 'full_text': '主推文正文', 'name': '甲', 'screen_name': 'a', 'user_id': 'u1',
            'media': [{'type': 'photo', 'original': 'https://pbs.twimg.com/media/MAIN1?format=jpg&name=orig'}],
        },
        {
            'id': '2', 'full_text': '转发时写的话', 'name': '乙', 'screen_name': 'b', 'user_id': 'u2', 'media': [],
            'metadata': {'quoted_status_result': {'result': {
                'rest_id': '3',
                'legacy': {
                    'id_str': '3',
                    'full_text': '被引用推文的正文',
                    'extended_entities': {'media': [{
                        'type': 'photo', 'media_url_https': 'https://pbs.twimg.com/media/QUOTED1.jpg',
                    }]},
                },
            }}},
        },
        {
            'id': '4', 'name': '丙', 'screen_name': 'c', 'user_id': 'u3',
            'media': [{'type': 'photo', 'original': 'https://pbs.twimg.com/media/NOTEXT1?format=jpg&name=orig'}],
        },
    ])

    media = client_for(make_server()).get('/api/media').get_json()['media']

    texts = {item['id']: item['full_text'] for item in media}
    assert texts == {'MAIN1': '主推文正文', 'QUOTED1': '被引用推文的正文', 'NOTEXT1': ''}
