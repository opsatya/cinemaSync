"""Room-scoped Drive streaming: /api/rooms/<id>/stream?t=<stream token>."""
from google.auth.exceptions import RefreshError

from app.auth_middleware import encode_token
from app.drive_service import DriveNotConnected, DriveStreamError, drive_service
from app.models import Room

CONTENT = b'0123456789' * 100


def _drive_room(host_id='host-1', video_id='VID1'):
    return Room.create_room({'host_id': host_id, 'name': 'R',
                             'movie_source': {'type': 'google_drive', 'video_id': video_id, 'video_name': 'Movie'}})


def _fake_open_stream(calls):
    def fake(user_id, file_id, range_header=None):
        calls.append((user_id, file_id, range_header))
        start, end = 0, len(CONTENT) - 1
        status = 200
        headers = {'Content-Type': 'video/mp4', 'Accept-Ranges': 'bytes'}
        if range_header:
            spec = range_header.split('=', 1)[1]
            a, _, b = spec.partition('-')
            start, end, status = int(a), int(b) if b else len(CONTENT) - 1, 206
            headers['Content-Range'] = f'bytes {start}-{end}/{len(CONTENT)}'
        headers['Content-Length'] = str(end - start + 1)
        return status, headers, lambda: iter([CONTENT[start:end + 1]])
    return fake


def _join(client, auth_headers, room, user_id):
    return client.post(f"/api/rooms/{room['room_id']}/join", json={}, headers=auth_headers(user_id=user_id))


def _stream_token(client, auth_headers, room, user_id):
    resp = client.get(f"/api/rooms/{room['room_id']}/stream-token", headers=auth_headers(user_id=user_id))
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()['token']


def test_viewer_streams_hosts_video_with_range(client, auth_headers, monkeypatch):
    calls = []
    monkeypatch.setattr(drive_service, 'open_stream', _fake_open_stream(calls))
    room = _drive_room()
    _join(client, auth_headers, room, 'viewer-1')
    token = _stream_token(client, auth_headers, room, 'viewer-1')

    resp = client.get(f"/api/rooms/{room['room_id']}/stream?t={token}&v=VID1", headers={'Range': 'bytes=100-199'})

    assert resp.status_code == 206
    assert resp.headers['Content-Range'] == f'bytes 100-199/{len(CONTENT)}'
    assert resp.data == CONTENT[100:200]
    # The file id comes from the room and the credentials are the host's.
    assert calls == [('host-1', 'VID1', 'bytes=100-199')]


def test_stream_token_requires_room_membership(client, auth_headers):
    room = _drive_room()
    resp = client.get(f"/api/rooms/{room['room_id']}/stream-token", headers=auth_headers(user_id='stranger'))
    assert resp.status_code == 403
    assert resp.get_json()['code'] == 'not_in_room'


def test_stream_rejects_missing_or_wrong_purpose_tokens(client, make_jwt):
    room = _drive_room()
    assert client.get(f"/api/rooms/{room['room_id']}/stream").status_code == 401
    # A normal login JWT must not work as a stream token.
    resp = client.get(f"/api/rooms/{room['room_id']}/stream?t={make_jwt(user_id='host-1')}")
    assert resp.status_code == 401


def test_stream_token_is_scoped_to_one_room(client, auth_headers, monkeypatch):
    monkeypatch.setattr(drive_service, 'open_stream', _fake_open_stream([]))
    room_a, room_b = _drive_room(), _drive_room(video_id='OTHER')
    token_a = encode_token({'room_id': room_a['room_id'], 'user_id': 'host-1'}, 5, purpose='stream')
    resp = client.get(f"/api/rooms/{room_b['room_id']}/stream?t={token_a}")
    assert resp.status_code == 401


def test_old_open_stream_endpoint_is_gone(client):
    """/api/stream/<id>?owner=user&user_id=X used to stream anyone's Drive file unauthenticated."""
    assert client.get('/api/stream/FILE1?owner=user&user_id=u-123').status_code == 404


def test_stream_reports_video_changed(client, auth_headers, monkeypatch):
    monkeypatch.setattr(drive_service, 'open_stream', _fake_open_stream([]))
    room = _drive_room()
    token = _stream_token(client, auth_headers, room, 'host-1')
    resp = client.get(f"/api/rooms/{room['room_id']}/stream?t={token}&v=OLD")
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'video_changed'


def test_stream_explains_expired_host_drive_to_viewers(client, auth_headers, monkeypatch):
    def raise_refresh(*a, **k):
        raise RefreshError('invalid_grant')

    monkeypatch.setattr(drive_service, 'open_stream', raise_refresh)
    room = _drive_room()
    _join(client, auth_headers, room, 'viewer-1')
    token = _stream_token(client, auth_headers, room, 'viewer-1')
    body = client.get(f"/api/rooms/{room['room_id']}/stream?t={token}").get_json()
    assert body['code'] == 'host_drive_reauth_required'
    assert 'Ask the host' in body['message']


def test_stream_when_host_never_connected_drive(client, auth_headers, monkeypatch):
    def not_connected(*a, **k):
        raise DriveNotConnected('host-1')

    monkeypatch.setattr(drive_service, 'open_stream', not_connected)
    room = _drive_room()
    token = _stream_token(client, auth_headers, room, 'host-1')
    resp = client.get(f"/api/rooms/{room['room_id']}/stream?t={token}")
    assert resp.status_code == 409
    assert resp.get_json()['code'] == 'host_drive_not_connected'


def test_stream_maps_deleted_drive_file_to_404(client, auth_headers, monkeypatch):
    def gone(*a, **k):
        raise DriveStreamError(404, 'not_found', 'This video is no longer in the host\'s Google Drive.')

    monkeypatch.setattr(drive_service, 'open_stream', gone)
    room = _drive_room()
    token = _stream_token(client, auth_headers, room, 'host-1')
    resp = client.get(f"/api/rooms/{room['room_id']}/stream?t={token}")
    assert resp.status_code == 404
    assert resp.get_json()['code'] == 'drive_not_found'


def test_closed_room_stops_streaming(client, auth_headers, monkeypatch):
    monkeypatch.setattr(drive_service, 'open_stream', _fake_open_stream([]))
    room = _drive_room()
    token = _stream_token(client, auth_headers, room, 'host-1')
    Room.deactivate_room(room['room_id'])
    assert client.get(f"/api/rooms/{room['room_id']}/stream?t={token}").status_code == 410


def test_stream_never_serves_a_document_type(client, auth_headers, monkeypatch):
    """Even if Drive returns text/html, the proxy must not let it render on our origin."""
    def html_stream(user_id, file_id, range_header=None):
        return 200, {'Content-Type': 'text/html; charset=utf-8'}, lambda: iter([b'<script>x</script>'])
    monkeypatch.setattr(drive_service, 'open_stream', html_stream)
    room = _drive_room()
    token = _stream_token(client, auth_headers, room, 'host-1')
    resp = client.get(f"/api/rooms/{room['room_id']}/stream?t={token}&v=VID1")
    assert resp.headers['Content-Type'] == 'application/octet-stream'
    assert resp.headers['X-Content-Type-Options'] == 'nosniff'
    assert 'sandbox' in resp.headers['Content-Security-Policy']
