from app.drive_service import drive_service
from app.models import Room


def test_create_room_validates_input(client, auth_headers):
    h = auth_headers(user_id='host-1')
    assert client.post('/api/rooms/', json={'name': '  '}, headers=h).get_json()['message'] == 'Room name is required.'
    resp = client.post('/api/rooms/', json={'name': 'R', 'movie_source': {'type': 'direct_link', 'value': 'javascript:alert(1)'}}, headers=h)
    assert resp.status_code == 400 and 'http' in resp.get_json()['message']
    resp = client.post('/api/rooms/', data='not json', content_type='application/json', headers=h)
    assert resp.status_code == 400 and resp.get_json()['code'] == 'invalid_json'


def test_create_room_with_drive_video_checks_host_access(client, auth_headers, monkeypatch):
    h = auth_headers(user_id='host-1')
    monkeypatch.setattr(drive_service, 'get_user_file', lambda uid, fid: None)
    resp = client.post('/api/rooms/', json={'name': 'R', 'movie_source': {'type': 'googleDrive', 'video_id': 'X'}}, headers=h)
    assert resp.status_code == 400 and resp.get_json()['code'] == 'drive_file_unavailable'

    monkeypatch.setattr(drive_service, 'get_user_file', lambda uid, fid: {'id': fid, 'name': 'Movie.mp4', 'mimeType': 'video/mp4'})
    resp = client.post('/api/rooms/', json={'name': 'R', 'password': 'pw',
                                            'movie_source': {'type': 'google_drive', 'video_id': 'X'}}, headers=h)
    assert resp.status_code == 201
    room = resp.get_json()['room']
    assert room['movie_source']['video_name'] == 'Movie.mp4'
    assert room['password_required'] is True
    assert 'password_hash' not in room


def test_password_room_details_hidden_until_joined(client, auth_headers):
    room = Room.create_room({'host_id': 'host-1', 'name': 'Secret', 'password': 'pw',
                             'movie_source': {'type': 'direct_link', 'value': 'https://x.test/a.mp4'}})
    outsider = client.get(f"/api/rooms/{room['room_id']}", headers=auth_headers(user_id='u-2')).get_json()['room']
    assert 'movie_source' not in outsider and outsider['password_required'] is True

    assert client.post(f"/api/rooms/{room['room_id']}/join", json={'password': 'nope'},
                       headers=auth_headers(user_id='u-2')).status_code == 401
    assert client.post(f"/api/rooms/{room['room_id']}/join", json={'password': 'pw'},
                       headers=auth_headers(user_id='u-2')).status_code == 200
    member = client.get(f"/api/rooms/{room['room_id']}", headers=auth_headers(user_id='u-2')).get_json()['room']
    assert member['movie_source']['value'] == 'https://x.test/a.mp4'


def test_room_lookup_is_case_insensitive_and_404_is_clean(client, auth_headers):
    room = Room.create_room({'host_id': 'h', 'name': 'R', 'movie_source': {'type': 'none'}})
    assert client.get(f"/api/rooms/{room['room_id'].lower()}", headers=auth_headers()).status_code == 200
    resp = client.get('/api/rooms/NOPE1234', headers=auth_headers())
    assert resp.status_code == 404 and resp.get_json()['code'] == 'room_not_found'


def test_unknown_route_and_server_errors_are_json(client, auth_headers, monkeypatch):
    resp = client.get('/api/does-not-exist')
    assert resp.status_code == 404 and resp.get_json()['success'] is False

    def boom(*a, **k):
        raise RuntimeError('secret internal detail')

    monkeypatch.setattr(Room, 'find_by_user_id', boom)
    resp = client.get('/api/rooms/my-rooms', headers=auth_headers())
    assert resp.status_code == 500
    assert 'secret internal detail' not in resp.get_data(as_text=True)


def test_database_outage_returns_503(client, auth_headers, monkeypatch):
    from pymongo.errors import ServerSelectionTimeoutError

    def down(*a, **k):
        raise ServerSelectionTimeoutError('no servers')

    monkeypatch.setattr(Room, 'find_by_user_id', down)
    resp = client.get('/api/rooms/my-rooms', headers=auth_headers())
    assert resp.status_code == 503 and resp.get_json()['code'] == 'database_unavailable'


def test_api_health_reports_database_state(client, monkeypatch):
    assert client.get('/api/health').status_code == 200
    monkeypatch.setattr('app.routes.ping_db', lambda: False)
    resp = client.get('/api/health')
    assert resp.status_code == 503 and resp.get_json()['database'] == 'unreachable'


def test_delete_room_is_host_only_and_closes_it(client, auth_headers):
    room = Room.create_room({'host_id': 'host-1', 'name': 'R', 'movie_source': {'type': 'none'}})
    assert client.delete(f"/api/rooms/{room['room_id']}", headers=auth_headers(user_id='other')).status_code == 403
    assert client.delete(f"/api/rooms/{room['room_id']}", headers=auth_headers(user_id='host-1')).status_code == 200
    assert Room.find_by_id(room['room_id'])['is_active'] is False


def test_expired_session_gets_specific_code(client, make_jwt):
    token = make_jwt(expires_minutes=-1)
    resp = client.get('/api/rooms/my-rooms', headers={'Authorization': f'Bearer {token}'})
    assert resp.status_code == 401 and resp.get_json()['code'] == 'session_expired'


def test_production_refuses_unsafe_config(monkeypatch):
    import pytest
    from app.config import reload_settings
    monkeypatch.setenv('FLASK_ENV', 'production')
    monkeypatch.setenv('JWT_SECRET', 'short')
    reload_settings()
    from app import create_app
    with pytest.raises(RuntimeError, match='JWT_SECRET'):
        create_app()


def test_drive_source_must_be_a_video(client, auth_headers, monkeypatch):
    monkeypatch.setattr(drive_service, 'get_user_file',
                        lambda uid, fid: {'id': fid, 'name': 'page.html', 'mimeType': 'text/html'})
    resp = client.post('/api/rooms/', json={'name': 'R', 'movie_source': {'type': 'google_drive', 'video_id': 'X'}},
                       headers=auth_headers(user_id='host-1'))
    assert resp.status_code == 400 and resp.get_json()['code'] == 'not_a_video'


def test_public_room_list_exposes_summary_only(client):
    Room.create_room({'host_id': 'host-1', 'name': 'Open', 'password': 'pw', 'is_private': False,
                      'movie_source': {'type': 'direct_link', 'value': 'https://x.test/a.mp4'}})
    rooms = client.get('/api/rooms/').get_json()['rooms']
    assert rooms and all('movie_source' not in r and 'participants' not in r and 'playlist' not in r for r in rooms)
    assert rooms[0]['password_required'] is True and rooms[0]['participant_count'] == 0
