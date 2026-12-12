import hmac
import logging
import os
import secrets
from urllib.parse import urlencode, urlparse

import jwt
from flask import Blueprint, g, jsonify, redirect, request
from google_auth_oauthlib.flow import Flow

from app.auth_middleware import decode_token, encode_token, token_required
from app.config import settings
from app.drive_service import DRIVE_SCOPES, drive_service
from app.errors import ApiError
from app.models import UserToken

# Google may return a superset of scopes (include_granted_scopes); without this
# oauthlib raises "Scope has changed" and the whole callback fails.
os.environ.setdefault('OAUTHLIB_RELAX_TOKEN_SCOPE', '1')

log = logging.getLogger(__name__)
google_bp = Blueprint('google_oauth', __name__, url_prefix='/api/google')

SCOPES = list(DRIVE_SCOPES)
STATE_PURPOSE = 'google_oauth'
# Binds the OAuth round-trip to the browser that started it, so someone can't
# send a victim their own consent link and capture the victim's Drive tokens.
NONCE_COOKIE = 'cs_oauth_nonce'
NONCE_COOKIE_PATH = '/api/google/auth'


def _build_flow():
    missing = settings.google_oauth_missing()
    if missing:
        raise ApiError('Google Drive is not configured on the server. Please contact the administrator.',
                       503, 'drive_not_configured')
    flow = Flow.from_client_config(
        {'web': {
            'client_id': settings.GOOGLE_CLIENT_ID,
            'client_secret': settings.GOOGLE_CLIENT_SECRET,
            'project_id': settings.GOOGLE_PROJECT_ID or '',
            'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
            'token_uri': 'https://oauth2.googleapis.com/token',
        }},
        scopes=SCOPES,
    )
    flow.redirect_uri = settings.GOOGLE_REDIRECT_URI
    return flow


def _safe_return_path(value):
    """Only same-site relative paths, so the callback can't become an open redirect."""
    if value and value.startswith('/') and not value.startswith('//') and '\\' not in value:
        return value[:300]
    return None


def _frontend_url(path=None, **params):
    base = settings.OAUTH_SUCCESS_REDIRECT or '/'
    if path:
        parsed = urlparse(base)
        origin = f'{parsed.scheme}://{parsed.netloc}' if parsed.netloc else ''
        base = settings.FRONTEND_URL + path if settings.FRONTEND_URL else origin + path
    sep = '&' if '?' in base else '?'
    return f'{base}{sep}{urlencode(params)}' if params else base


def _extract_user_id_from_state(state_value):
    """Returns (user_id, return_path); user_id is None unless `state` is a
    valid, unexpired token this backend minted for the OAuth flow."""
    if not state_value:
        return None, None
    try:
        data = decode_token(state_value, purpose=STATE_PURPOSE)
        return data.get('user_id'), _safe_return_path(data.get('return_to'))
    except jwt.InvalidTokenError:
        return None, None


@google_bp.route('/health', methods=['GET'])
def health():
    """Lets the UI decide whether to offer 'Connect Google Drive'. No secrets."""
    missing = settings.google_oauth_missing()
    return jsonify({'success': True, 'env_ok': not missing, 'missing': missing})


@google_bp.route('/auth/url', methods=['GET'])
@token_required
def get_auth_url():
    flow = _build_flow()
    nonce = secrets.token_urlsafe(24)
    state = encode_token(
        {'user_id': g.current_user_id, 'nonce': nonce,
         'return_to': _safe_return_path(request.args.get('return_to'))},
        settings.OAUTH_STATE_EXPIRES_MIN, purpose=STATE_PURPOSE,
    )
    url, _ = flow.authorization_url(access_type='offline', include_granted_scopes='true',
                                    prompt='consent', state=state)
    resp = jsonify({'success': True, 'auth_url': url})
    resp.set_cookie(NONCE_COOKIE, nonce, max_age=settings.OAUTH_STATE_EXPIRES_MIN * 60,
                    path=NONCE_COOKIE_PATH, httponly=True, samesite='Lax', secure=request.is_secure)
    return resp


def _nonce_matches(state_value, cookie_value):
    try:
        expected = decode_token(state_value, purpose=STATE_PURPOSE).get('nonce')
    except jwt.InvalidTokenError:
        return False
    return bool(expected and cookie_value) and hmac.compare_digest(str(expected), str(cookie_value))


@google_bp.route('/tokens/status', methods=['GET'])
@token_required
def tokens_status():
    return jsonify({'success': True, 'connected': UserToken.is_connected(g.current_user_id)})


@google_bp.route('/auth/callback', methods=['GET'])
def auth_callback():
    """Google redirects the browser here. Always send the browser back to the
    app with ?drive=connected or ?drive=error&drive_error=<code>, never a raw
    JSON error page."""
    state_value = request.args.get('state')
    user_id, return_path = _extract_user_id_from_state(state_value)

    def done(url):
        resp = redirect(url)
        resp.delete_cookie(NONCE_COOKIE, path=NONCE_COOKIE_PATH)
        return resp

    def fail(code):
        log.info('Google OAuth callback failed: %s', code)
        return done(_frontend_url(return_path, drive='error', drive_error=code))

    if request.args.get('error'):
        return fail('access_denied' if request.args.get('error') == 'access_denied' else 'google_error')
    if not user_id or not _nonce_matches(state_value, request.cookies.get(NONCE_COOKIE)):
        return fail('state_invalid')
    code = request.args.get('code')
    if not code:
        return fail('missing_code')

    try:
        flow = _build_flow()
        flow.fetch_token(code=code)
    except ApiError:
        return fail('not_configured')
    except Exception as e:
        log.warning('Google token exchange failed: %s', e)
        return fail('token_exchange_failed')

    creds = flow.credentials
    granted = set(creds.granted_scopes or []) or set((flow.oauth2session.token or {}).get('scope') or [])
    if granted and DRIVE_SCOPES[0] not in granted:
        return fail('drive_permission_missing')

    try:
        existing = UserToken.get_tokens(user_id, 'google') or {}
    except Exception:
        existing = {}
    saved = UserToken.save_tokens(user_id, 'google', {
        'access_token': creds.token,
        'refresh_token': creds.refresh_token or existing.get('refresh_token'),
        'token_type': 'Bearer',
        'scope': ' '.join(sorted(granted)) if granted else ' '.join(SCOPES),
        'expiry': creds.expiry.isoformat() if creds.expiry else None,
    })
    if not saved:
        return fail('token_storage_failed')

    drive_service.forget_user(user_id)
    log.info('Google Drive connected for user %s', user_id)
    return done(_frontend_url(return_path, drive='connected'))
