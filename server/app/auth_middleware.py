"""Backend JWT helpers.

Three kinds of token are signed with JWT_SECRET, told apart by `purpose`:
  - session tokens (no purpose)      : issued by /api/auth/exchange, sent as Bearer
  - purpose='stream'                 : room-scoped, put in <video src> query strings
  - purpose='google_oauth'           : short-lived OAuth `state`
A token minted for one purpose is rejected everywhere else, so a leaked
stream URL can never be replayed as a login session."""
from datetime import datetime, timedelta, timezone
from functools import wraps

import jwt
from flask import g, request

from app.config import settings
from app.errors import error_response

ALGORITHM = 'HS256'


def _now():
    return datetime.now(timezone.utc)


def encode_token(claims, expires_minutes, purpose=None):
    payload = dict(claims)
    if purpose:
        payload['purpose'] = purpose
    payload['iat'] = _now()
    payload['exp'] = _now() + timedelta(minutes=expires_minutes)
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGORITHM)


def decode_token(token, purpose=None):
    """Return claims, or raise jwt.InvalidTokenError (ExpiredSignatureError is a subclass)."""
    data = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGORITHM])
    if data.get('purpose') != purpose:
        raise jwt.InvalidTokenError('Token purpose mismatch')
    return data


def create_session_token(user_id, name=None, email=None):
    return encode_token({'user_id': user_id, 'name': name, 'email': email}, settings.JWT_EXPIRES_MIN)


def bearer_token():
    header = request.headers.get('Authorization', '')
    if header.startswith('Bearer '):
        return header.split(' ', 1)[1].strip() or None
    return None


def token_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        token = bearer_token()
        if not token:
            return error_response('Please sign in to continue.', 401, 'auth_required')
        try:
            data = decode_token(token)
        except jwt.ExpiredSignatureError:
            return error_response('Your session has expired. Please sign in again.', 401, 'session_expired')
        except jwt.InvalidTokenError:
            return error_response('Your session is invalid. Please sign in again.', 401, 'session_invalid')

        user_id = data.get('user_id')
        if not user_id:
            return error_response('Your session is invalid. Please sign in again.', 401, 'session_invalid')
        g.current_user_id = str(user_id)
        g.current_user_name = data.get('name')
        g.current_user_email = data.get('email')
        return f(*args, **kwargs)

    return decorated
