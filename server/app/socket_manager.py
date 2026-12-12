"""Real-time room events.

Membership model: a user is in a room's `participants` list while at least
one of their browser tabs (socket connections) has joined it. Closing one of
two tabs keeps them in; closing the last removes them. Disconnects never
close the room — only the host deleting it does."""
import logging
import math
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timezone

import jwt
from flask import request, session
from flask_socketio import ConnectionRefusedError, SocketIO, emit, join_room, leave_room

from app.auth_middleware import decode_token
from app.models import Room, effective_playback, public_room
from app.utils import SlidingWindowLimiter, get_allowed_origins

log = logging.getLogger(__name__)

socketio = SocketIO(async_mode='eventlet', logger=False, engineio_logger=False)

JOIN_LIMITER = SlidingWindowLimiter(limit=20, per_seconds=60)     # password guessing
CHAT_LIMITER = SlidingWindowLimiter(limit=10, per_seconds=10)
REACTION_LIMITER = SlidingWindowLimiter(limit=20, per_seconds=10)
PLAYBACK_LIMITER = SlidingWindowLimiter(limit=60, per_seconds=10)

MAX_CHAT_LENGTH = 500
ALLOWED_REACTIONS = {'😀', '😂', '😮', '😢', '👍', '👏', '❤️', '🔥', '🎉', '🍿'}

# (room_id, user_id) -> set of socket ids. Single-process state, which is why
# gunicorn runs exactly one eventlet worker (see Dockerfile).
_connections = defaultdict(set)
_conn_lock = threading.Lock()

# Kept for backwards compatibility with tests that inspect it.
_JOIN_ROOM_ATTEMPTS = JOIN_LIMITER._hits


def _fail(message, code=None):
    """Return an error both as the ack value and as an 'error' event."""
    payload = {'message': message}
    if code:
        payload['code'] = code
    emit('error', payload)
    return {'error': message, 'code': code}


def _track(room_id, user_id, sid):
    with _conn_lock:
        _connections[(room_id, user_id)].add(sid)


def _untrack(room_id, user_id, sid):
    """Returns True if that was the user's last connection to the room."""
    with _conn_lock:
        sids = _connections.get((room_id, user_id))
        if not sids:
            return True
        sids.discard(sid)
        if not sids:
            _connections.pop((room_id, user_id), None)
            return True
        return False


def _untrack_if_not_joined(room_id, user_id, sid):
    if session.get('room_id') != room_id:
        _untrack(room_id, user_id, sid)


def _leave_current_room(sid):
    room_id = session.get('room_id')
    user_id = session.get('user_id')
    if not room_id or not user_id:
        return
    leave_room(room_id)
    session.pop('room_id', None)
    if _untrack(room_id, user_id, sid):
        try:
            room = Room.remove_participant(room_id, user_id)
            emit('user_left', {'user_id': user_id, 'room_id': room_id,
                               'participants': (public_room(room) or {}).get('participants', [])}, to=room_id)
        except ValueError:
            pass
        except Exception as e:
            log.warning('Removing %s from room %s failed: %s', user_id, room_id, e)


def init_socketio(app):
    socketio.init_app(
        app,
        cors_allowed_origins=get_allowed_origins(),
        async_mode='eventlet',
        ping_interval=25,
        ping_timeout=20,
        max_http_buffer_size=64 * 1024,
    )
    return socketio


@socketio.on('connect')
def handle_connect(auth):
    # ConnectionRefusedError reaches the client as connect_error with this
    # message, so it can tell "log in again" apart from network trouble.
    token = (auth or {}).get('token') if isinstance(auth, dict) else None
    token = token or request.args.get('token')
    if not token:
        raise ConnectionRefusedError('session_invalid')
    try:
        data = decode_token(token)
    except jwt.InvalidTokenError:
        raise ConnectionRefusedError('session_invalid')
    user_id = str(data.get('user_id') or '')
    if not user_id:
        raise ConnectionRefusedError('session_invalid')
    session['user_id'] = user_id
    session['name'] = data.get('name') or 'Guest'
    emit('connection_response', {'status': 'connected'})


@socketio.on('disconnect')
def handle_disconnect():
    _leave_current_room(request.sid)


@socketio.on('join_room')
def handle_join_room(data):
    user_id = session.get('user_id')
    if not user_id:
        return _fail('Please sign in again.', 'auth_required')
    room_id = str((data or {}).get('room_id') or '').strip().upper()
    if not room_id:
        return _fail('Room ID is required', 'validation_error')
    if JOIN_LIMITER.hit(user_id):
        return _fail('Too many join attempts. Please wait a moment and try again.', 'rate_limited')

    try:
        room = Room.find_by_id(room_id)
        if not room:
            return _fail('Room not found', 'room_not_found')
        if not room.get('is_active', True):
            return _fail('Room is no longer active', 'room_closed')

        is_host = str(room.get('host_id')) == user_id
        if not is_host and not Room.check_password(room, (data or {}).get('password')):
            return _fail('Invalid password', 'invalid_password')

        if session.get('room_id') and session.get('room_id') != room_id:
            _leave_current_room(request.sid)

        # Track before writing to the DB, so a concurrent disconnect of this
        # user's previous socket doesn't see "last connection" and remove them.
        _track(room_id, user_id, request.sid)
        room = Room.add_participant(room_id, user_id, session.get('name'))
    except ValueError as e:
        _untrack_if_not_joined(room_id, user_id, request.sid)
        return _fail(str(e), 'room_full')
    except Exception as e:
        _untrack_if_not_joined(room_id, user_id, request.sid)
        log.exception('join_room failed: %s', e)
        return _fail('Could not join the room. Please try again.', 'server_error')

    join_room(room_id)
    session['room_id'] = room_id

    safe = public_room(room)
    emit('user_joined', {'user_id': user_id, 'room_id': room_id, 'participants': safe['participants']},
         to=room_id)
    emit('room_joined', {'room': {k: safe.get(k) for k in (
        'room_id', 'name', 'description', 'movie_source', 'enable_chat', 'enable_reactions',
        'participants', 'playback_state', 'host_id', 'host_name', 'playlist', 'is_private', 'password_required',
    )}, 'server_time': datetime.now(timezone.utc).isoformat()})
    return {'ok': True}


@socketio.on('leave_room')
def handle_leave_room(data=None):
    room_id = session.get('room_id')
    _leave_current_room(request.sid)
    if room_id:
        emit('room_left', {'room_id': room_id})
    return {'ok': True}


def _in_room(data):
    """(user_id, room_id) if this connection has joined the room it's talking about."""
    user_id = session.get('user_id')
    room_id = str((data or {}).get('room_id') or '').strip().upper()
    if not user_id:
        return None, None, _fail('Please sign in again.', 'auth_required')
    if not room_id or session.get('room_id') != room_id:
        return None, None, _fail('You are not in this room. Please rejoin.', 'not_in_room')
    return user_id, room_id, None


@socketio.on('update_playback')
def on_update_playback(data):
    user_id, room_id, err = _in_room(data)
    if err:
        return err
    state = (data or {}).get('playback_state') or {}
    try:
        current_time = float(state.get('current_time', 0))
    except (TypeError, ValueError):
        current_time = -1
    if not isinstance(state.get('is_playing'), bool) or not math.isfinite(current_time) or current_time < 0:
        return _fail('Invalid playback state', 'validation_error')
    if PLAYBACK_LIMITER.hit(user_id):
        return {'error': 'rate_limited'}

    room = Room.find_by_id(room_id)
    if not room or not room.get('is_active', True):
        return _fail('This room has been closed by the host.', 'room_closed')
    if str(room.get('host_id')) != user_id:
        return _fail('Only the host can control playback', 'host_only')

    saved = Room.update_playback_state(room_id, {'is_playing': state['is_playing'], 'current_time': current_time})
    emit('playback_updated', {
        'playback_state': {**effective_playback(saved), 'last_updated': saved['last_updated'].isoformat()},
        'updated_by': user_id,
    }, to=room_id, include_self=False)
    return {'ok': True}


@socketio.on('chat_message')
def handle_chat_message(data):
    user_id, room_id, err = _in_room(data)
    if err:
        return err
    message = (data or {}).get('message')
    if not isinstance(message, str) or not message.strip():
        return _fail('Message is required', 'validation_error')
    message = message.strip()[:MAX_CHAT_LENGTH]
    if CHAT_LIMITER.hit(user_id):
        return _fail('You are sending messages too fast.', 'rate_limited')
    room = Room.find_by_id(room_id)
    if not room or not room.get('enable_chat', True):
        return _fail('Chat is disabled in this room', 'chat_disabled')
    emit('new_chat_message', {
        'id': uuid.uuid4().hex, 'room_id': room_id, 'user_id': user_id, 'user_name': session.get('name'),
        'message': message, 'timestamp': datetime.now(timezone.utc).isoformat(),
    }, to=room_id)
    return {'ok': True}


@socketio.on('reaction')
def handle_reaction(data):
    user_id, room_id, err = _in_room(data)
    if err:
        return err
    reaction = (data or {}).get('reaction')
    if reaction not in ALLOWED_REACTIONS:
        return _fail('Unsupported reaction', 'validation_error')
    if REACTION_LIMITER.hit(user_id):
        return {'error': 'rate_limited'}
    room = Room.find_by_id(room_id)
    if not room or not room.get('enable_reactions', True):
        return _fail('Reactions are disabled in this room', 'reactions_disabled')
    emit('new_reaction', {'room_id': room_id, 'user_id': user_id, 'user_name': session.get('name'),
                          'reaction': reaction}, to=room_id)
    return {'ok': True}
