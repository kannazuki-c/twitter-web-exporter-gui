"""导出 zip：按当前筛选打包推文和已下载的媒体"""
import io
import json
import zipfile

import pytest

from tweet_utils import extract_author_fields, iter_tweet_media


@pytest.fixture
def api(make_server, client_for, db_pair, records):
    db, _ = db_pair
    db.insert_multiple(records)
    srv = make_server()
    return srv, client_for(srv)


def _download_all(srv, workdir, records, skip=()):
    """给全部媒体在磁盘上放一个文件（视频要大于 1KB 才算已下载）"""
    written = {}
    for record in records:
        for ref in iter_tweet_media(record):
            if ref.media_id in skip or ref.media_id in written:
                continue
            data = (ref.media_id.encode() * 200)[:2048]
            (workdir / 'downloads' / ref.file_name).write_bytes(data)
            written[ref.media_id] = data
    srv.media_index.refresh()
    return written


def _unzip(response):
    assert response.status_code == 200
    assert response.mimetype == 'application/zip'
    assert 'attachment' in response.headers['Content-Disposition']
    zf = zipfile.ZipFile(io.BytesIO(response.get_data()))
    assert zf.testzip() is None
    return zf


def test_full_export_contains_every_tweet_and_media(api, records, workdir):
    srv, client = api
    written = _download_all(srv, workdir, records)

    summary = client.get('/api/export/summary').get_json()
    assert summary['tweets'] == len(records)
    assert summary['media'] == len(written) and summary['missing_media'] == 0
    assert summary['media_bytes'] == sum(len(d) for d in written.values())

    zf = _unzip(client.get('/api/export/zip'))
    tweets = json.loads(zf.read('tweets.json'))
    assert {t['id'] for t in tweets} == {r['id'] for r in records}
    assert not any('doc_id' in t or any(k.startswith('_') for k in t) for t in tweets)
    media = {name[len('media/'):] for name in zf.namelist() if name.startswith('media/')}
    assert len(media) == len(written)
    for ref in (ref for r in records for ref in iter_tweet_media(r)):
        assert zf.read(f'media/{ref.file_name}') == written[ref.media_id]


def test_exported_json_can_be_imported_again(api, records, workdir, db_pair):
    from database import TweetDatabase

    _, client = api
    tweets = json.loads(_unzip(client.get('/api/export/zip')).read('tweets.json'))
    other = TweetDatabase(str(workdir / 'reimport.sqlite'))
    try:
        other.insert_multiple(tweets)
        assert other.count() == len(records)
    finally:
        other.close()


def test_timeline_export_follows_author_filter(api, records, workdir):
    srv, client = api
    _download_all(srv, workdir, records)
    target = next(r for r in records if list(iter_tweet_media(r, include_quoted=False)))
    screen_name = extract_author_fields(target)['screen_name']
    expected = {r['id'] for r in records if extract_author_fields(r)['screen_name'] == screen_name}

    query = f'author_key=screen_name&author_value={screen_name}'
    zf = _unzip(client.get(f'/api/export/zip?{query}'))
    assert {t['id'] for t in json.loads(zf.read('tweets.json'))} == expected
    # 引用推文里的媒体跟着推文一起导出
    expected_media = {ref.file_name for r in records if r['id'] in expected for ref in iter_tweet_media(r)}
    assert {n[len('media/'):] for n in zf.namelist() if n.startswith('media/')} == expected_media


def test_gallery_export_follows_media_type(api, records, workdir):
    srv, client = api
    _download_all(srv, workdir, records)
    videos = {ref.file_name for r in records for ref in iter_tweet_media(r) if ref.type == 'video'}
    assert videos, '测试数据里应当有视频'

    zf = _unzip(client.get('/api/export/zip?mode=gallery&type=video'))
    assert {n[len('media/'):] for n in zf.namelist() if n.startswith('media/')} == videos
    owners = {r['id'] for r in records if any(ref.type == 'video' for ref in iter_tweet_media(r))}
    assert {t['id'] for t in json.loads(zf.read('tweets.json'))} == owners


def test_missing_media_is_counted_and_left_out(api, records, workdir):
    srv, client = api
    first = next(ref for r in records for ref in iter_tweet_media(r))
    _download_all(srv, workdir, records, skip={first.media_id})
    (workdir / 'downloads' / (first.media_id + '.jpg.aria2')).write_bytes(b'partial')

    summary = client.get('/api/export/summary').get_json()
    assert summary['missing_media'] == 1
    assert f'media/{first.file_name}' not in _unzip(client.get('/api/export/zip')).namelist()


def test_tweets_only_export(api, records, workdir):
    srv, client = api
    _download_all(srv, workdir, records)
    assert client.get('/api/export/summary?include_media=0').get_json()['media'] == 0
    zf = _unzip(client.get('/api/export/zip?include_media=0'))
    assert zf.namelist() == ['tweets.json']


def test_deleted_tweets_are_not_exported(api, records, db_pair):
    _, client = api
    db_pair[1].insert(records[0])
    tweets = json.loads(_unzip(client.get('/api/export/zip')).read('tweets.json'))
    assert records[0]['id'] not in {t['id'] for t in tweets}


def test_file_removed_after_planning_is_skipped(api, records, workdir):
    srv, _ = api
    _download_all(srv, workdir, records)
    plan = srv.exports.plan('timeline', filters={})
    (workdir / 'downloads' / plan.files[0].arcname[len('media/'):]).unlink()
    zf = zipfile.ZipFile(io.BytesIO(b''.join(srv.exports.stream(plan))))
    assert zf.testzip() is None
    assert plan.files[0].arcname not in zf.namelist() and len(zf.namelist()) == len(plan.files)


def test_zip_is_sent_in_pieces(api, records, workdir):
    """大文件要分块发送，不能在内存里攒完整个 zip"""
    srv, _ = api
    _download_all(srv, workdir, records)
    big = workdir / 'downloads' / next(ref for r in records for ref in iter_tweet_media(r)).file_name
    big.write_bytes(b'\0' * (3 * 1024 * 1024 + 5))
    plan = srv.exports.plan('timeline', filters={})
    chunks = list(srv.exports.stream(plan))
    assert max(len(c) for c in chunks) < 2 * 1024 * 1024
    zf = zipfile.ZipFile(io.BytesIO(b''.join(chunks)))
    assert zf.getinfo(f'media/{big.name}').file_size == big.stat().st_size


def test_viewer_can_export(make_server, client_for, db_pair, records):
    from services.access_control import normalize_login_accounts

    db_pair[0].insert_multiple(records)
    srv = make_server(login_enabled=True, login_accounts=normalize_login_accounts([
        {'username': 'guest', 'password': 'pw-guest', 'role': 'viewer'},
    ]))
    client = client_for(srv)
    client.raw.post('/login', data={'username': 'guest', 'password': 'pw-guest'})
    assert client.get('/api/export/summary').get_json()['tweets'] == len(records)
