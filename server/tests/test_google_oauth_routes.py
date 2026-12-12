from urllib.parse import parse_qs, urlparse

from app.auth_middleware import encode_token
from app.google_oauth_routes import STATE_PURPOSE, _extract_user_id_from_state


def test_extract_user_id_from_state_rejects_unsigned_payload():
    """An attacker-controlled, unsigned state like 'user_id=<victim>' must never
    resolve to that victim's user_id — state must be a validly signed JWT."""
    assert _extract_user_id_from_state('user_id=victim-123') == (None, None)


def test_session_jwt_is_not_accepted_as_oauth_state(make_jwt):
    """State tokens have their own purpose; a login JWT must not work as one."""
    assert _extract_user_id_from_state(make_jwt(user_id='u-1')) == (None, None)


def test_valid_state_resolves_user_and_safe_return_path():
    state = encode_token({'user_id': 'u-1', 'return_to': '/theater/ABC'}, 10, purpose=STATE_PURPOSE)
    assert _extract_user_id_from_state(state) == ('u-1', '/theater/ABC')
    evil = encode_token({'user_id': 'u-1', 'return_to': '//evil.example.com'}, 10, purpose=STATE_PURPOSE)
    assert _extract_user_id_from_state(evil) == ('u-1', None)


def test_auth_url_requires_authentication(client):
    resp = client.get('/api/google/auth/url')
    assert resp.status_code == 401


def test_callback_with_bad_state_redirects_back_to_app_with_error(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'OAUTH_SUCCESS_REDIRECT', 'http://localhost:5173/create-room')
    resp = client.get('/api/google/auth/callback?code=abc&state=forged')
    assert resp.status_code == 302
    query = parse_qs(urlparse(resp.headers['Location']).query)
    assert query == {'drive': ['error'], 'drive_error': ['state_invalid']}


def test_callback_when_user_denies_access(client, monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'OAUTH_SUCCESS_REDIRECT', 'http://localhost:5173/create-room')
    state = encode_token({'user_id': 'u-1'}, 10, purpose=STATE_PURPOSE)
    resp = client.get(f'/api/google/auth/callback?error=access_denied&state={state}')
    assert parse_qs(urlparse(resp.headers['Location']).query)['drive_error'] == ['access_denied']


def test_tokens_status_returns_connected_state(client, auth_headers, monkeypatch):
    from app.models import UserToken

    monkeypatch.setattr(UserToken, 'get_tokens',
                        lambda user_id, provider: {'access_token': 'tok', 'refresh_token': 'ref'})
    resp = client.get('/api/google/tokens/status', headers=auth_headers(user_id='u-1'))
    assert resp.status_code == 200
    assert resp.get_json() == {'success': True, 'connected': True}


def _configure_google(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, 'GOOGLE_CLIENT_ID', 'cid')
    monkeypatch.setattr(settings, 'GOOGLE_CLIENT_SECRET', 'secret')
    monkeypatch.setattr(settings, 'GOOGLE_REDIRECT_URI', 'http://localhost/api/google/auth/callback')
    monkeypatch.setattr(settings, 'OAUTH_SUCCESS_REDIRECT', 'http://localhost:5173/create-room')


def test_auth_url_sets_httponly_nonce_cookie_bound_to_state(client, auth_headers, monkeypatch):
    from app.auth_middleware import decode_token
    _configure_google(monkeypatch)
    resp = client.get('/api/google/auth/url', headers=auth_headers(user_id='u-1'))
    assert resp.status_code == 200
    cookie = resp.headers['Set-Cookie']
    assert 'cs_oauth_nonce=' in cookie and 'HttpOnly' in cookie and 'SameSite=Lax' in cookie
    nonce = cookie.split('cs_oauth_nonce=')[1].split(';')[0]
    state = parse_qs(urlparse(resp.get_json()['auth_url']).query)['state'][0]
    assert decode_token(state, purpose=STATE_PURPOSE)['nonce'] == nonce


def test_callback_rejects_valid_state_from_another_browser(client, monkeypatch):
    """Attacker's consent link opened by a victim: state is genuine but the
    victim's browser has no matching nonce cookie -> tokens must not be saved."""
    from app.models import UserToken
    _configure_google(monkeypatch)
    saved = []
    monkeypatch.setattr(UserToken, 'save_tokens', lambda *a, **k: saved.append(a) or True)
    state = encode_token({'user_id': 'attacker', 'nonce': 'n-1'}, 10, purpose=STATE_PURPOSE)
    resp = client.get(f'/api/google/auth/callback?code=abc&state={state}')
    assert parse_qs(urlparse(resp.headers['Location']).query)['drive_error'] == ['state_invalid']
    client.set_cookie('cs_oauth_nonce', 'different', path='/api/google/auth')
    resp = client.get(f'/api/google/auth/callback?code=abc&state={state}')
    assert parse_qs(urlparse(resp.headers['Location']).query)['drive_error'] == ['state_invalid']
    assert saved == []
