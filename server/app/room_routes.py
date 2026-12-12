import logging
import uuid
from datetime import datetime

import jwt
from flask import Blueprint, Response, g, jsonify, request, stream_with_context
from google.auth.exceptions import RefreshError
from werkzeug.security import generate_password_hash

from app.auth_middleware import decode_token, encode_token, token_required
from app.config import settings
from app.drive_service import DriveNotConnected, DriveStreamError, drive_service, is_video_file
from app.errors import ApiError, error_response
from app.models import Room, public_room
from app.socket_manager import socketio
from app.utils import clean_text, json_body, rate_limit, validate_video_url

log = logging.getLogger(__name__)
room_bp = Blueprint('room', __name__, url_prefix='/api/rooms')

STREAM_PURPOSE = 'stream'
_SOURCE_ALIASES = {
    'google_drive': 'google_drive', 'googledrive': 'google_drive', 'drive': 'google_drive',
    'direct_link': 'direct_link', 'directlink': 'direct_link', 'url': 'direct_link',
    'none': 'none', 'uploadlater': 'none', 'upload_later': 'none', '': 'none',
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_room_or_404(room_id):
    room = Room.find_by_id(room_id)
    if not room:
        raise ApiError('Room not found. Check the room code and try again.', 404, 'room_not_found')
    return room


def _get_active_room(room_id):
    room = _get_room_or_404(room_id)
    if not room.get('is_active', True):
        raise ApiError('This room has been closed by the host.', 410, 'room_closed')
    return room


def _require_host(room, action='do that'):
    if str(room.get('host_id')) != str(g.current_user_id):
        raise ApiError(f'Only the host can {action}.', 403, 'host_only')


def _is_member(room, user_id):
    uid = str(user_id)
    return str(room.get('host_id')) == uid or any(str(p.get('user_id')) == uid for p in room.get('participants', []))


def _drive_call(fn):
    """Translate Drive auth problems into messages the host can act on."""
    try:
        return fn()
    except DriveNotConnected:
        raise ApiError('Connect your Google Drive first.', 409, 'drive_not_connected')
    except RefreshError:
        raise ApiError('Your Google Drive connection has expired. Please reconnect Google Drive.',
                       409, 'drive_reauth_required')


def _verify_drive_access(user_id, video_id):
    """True if the user can currently read this Drive file and it is a video."""
    try:
        meta = drive_service.get_user_file(user_id, video_id)
    except Exception:
        return False
    return meta is not None and is_video_file(meta.get('mimeType'), meta.get('name'))


def _drive_source(user_id, video_id, video_name=''):
    """Build a google_drive movie_source after confirming the host can read the file."""
    video_id = clean_text(video_id, 'video_id', 200, required=True)
    meta = _drive_call(lambda: drive_service.get_user_file(user_id, video_id))
    if meta is None:
        raise ApiError('That video is not accessible in your Google Drive. It may have been deleted or unshared.',
                       400, 'drive_file_unavailable')
    if not is_video_file(meta.get('mimeType'), meta.get('name')):
        raise ApiError('That file is not a video. Please choose a video file (MP4 works best).',
                       400, 'not_a_video')
    return {'type': 'google_drive', 'video_id': video_id,
            'video_name': clean_text(video_name, 'video_name', 300) or meta.get('name') or 'Google Drive video',
            'mime_type': meta.get('mimeType')}


def _movie_source_from_payload(raw, user_id):
    if raw is None:
        return {'type': 'none'}
    if not isinstance(raw, dict):
        raise ApiError('movie_source must be an object.', 400, 'validation_error')
    kind = _SOURCE_ALIASES.get(str(raw.get('type') or '').strip().lower().replace('-', '_'))
    if kind is None:
        raise ApiError("movie_source.type must be 'google_drive', 'direct_link' or 'none'.", 400, 'validation_error')
    if kind == 'direct_link':
        return {'type': 'direct_link', 'value': validate_video_url(raw.get('value'))}
    if kind == 'google_drive':
        if not raw.get('video_id'):
            return {'type': 'none'}  # host will pick a video inside the theater
        return _drive_source(user_id, raw['video_id'], raw.get('video_name', ''))
    return {'type': 'none'}


def _broadcast(event, payload, room_id):
    try:
        socketio.emit(event, payload, to=room_id)
    except Exception as e:
        log.warning('Socket emit %s failed: %s', event, e)


# ---------------------------------------------------------------------------
# Rooms
# ---------------------------------------------------------------------------

def _room_summary(raw):
    room = public_room(raw)
    out = {k: room[k] for k in ('room_id', 'name', 'description', 'host_name', 'password_required',
                                'max_participants', 'created_at') if k in room}
    out['participant_count'] = len(room.get('participants') or [])
    return out


@room_bp.route('/', methods=['GET'])
def get_active_rooms():
    try:
        limit = min(max(int(request.args.get('limit', 20)), 1), 100)
        skip = max(int(request.args.get('skip', 0)), 0)
    except ValueError:
        raise ApiError('limit and skip must be numbers.', 400, 'validation_error')
    # Unauthenticated listing: summary fields only (no participants, playlist or video ids).
    rooms = [_room_summary(r) for r in Room.get_active_rooms(limit, skip)]
    return jsonify({'success': True, 'rooms': rooms, 'count': len(rooms),
                    'pagination': {'limit': limit, 'skip': skip}})


@room_bp.route('/', methods=['POST'])
@token_required
def create_room():
    data = json_body()
    # Accept the camelCase names older clients send.
    if 'movie_source' not in data and 'movieSource' in data:
        data['movie_source'] = {'type': data.get('movieSource'), 'value': data.get('movieLink')}
    for camel, snake in (('isPrivate', 'is_private'), ('enableChat', 'enable_chat'), ('enableReactions', 'enable_reactions')):
        if camel in data and snake not in data:
            data[snake] = data[camel]

    name = clean_text(data.get('name'), 'Room name', 80, required=True)
    description = clean_text(data.get('description'), 'Description', 500)
    password = data.get('password') or None
    if password is not None:
        password = clean_text(password, 'Password', 128) or None
    movie_source = _movie_source_from_payload(data.get('movie_source'), g.current_user_id)

    room = Room.create_room({
        'host_id': g.current_user_id,
        'host_name': g.current_user_name,
        'name': name,
        'description': description,
        'password': password,
        'is_private': bool(data.get('is_private', True)),
        'enable_chat': bool(data.get('enable_chat', True)),
        'enable_reactions': bool(data.get('enable_reactions', True)),
        'movie_source': movie_source,
    })
    log.info('Room %s created by %s', room['room_id'], g.current_user_id)
    return jsonify({'success': True, 'room': public_room(room), 'message': 'Room created'}), 201


@room_bp.route('/my-rooms', methods=['GET'])
@token_required
def get_my_rooms():
    rooms = [public_room(r) for r in Room.find_by_user_id(g.current_user_id)]
    return jsonify({'success': True, 'rooms': rooms, 'count': len(rooms)})


@room_bp.route('/<string:room_id>', methods=['GET'])
@token_required
def get_room(room_id):
    room = public_room(_get_room_or_404(room_id))
    # Don't reveal what a password-protected room is watching until you're in.
    if room['password_required'] and not _is_member(room, g.current_user_id):
        room = {k: room[k] for k in ('room_id', 'name', 'host_id', 'host_name', 'is_active',
                                      'is_private', 'password_required') if k in room}
    return jsonify({'success': True, 'room': room})


@room_bp.route('/<string:room_id>/join', methods=['POST'])
@rate_limit(limit=20, per=60)
@token_required
def join_room(room_id):
    room = _get_active_room(room_id)
    if not _is_member(room, g.current_user_id) and not Room.check_password(room, json_body().get('password')):
        raise ApiError('Incorrect room password.', 401, 'invalid_password')
    try:
        room = Room.add_participant(room['room_id'], g.current_user_id, g.current_user_name)
    except ValueError as e:
        raise ApiError(str(e), 409, 'room_full')
    return jsonify({'success': True, 'room': public_room(room), 'message': 'Joined room'})


@room_bp.route('/<string:room_id>/leave', methods=['POST'])
@token_required
def leave_room(room_id):
    room = Room.remove_participant(_get_room_or_404(room_id)['room_id'], g.current_user_id)
    return jsonify({'success': True, 'room': public_room(room), 'message': 'Left room'})


@room_bp.route('/<string:room_id>', methods=['PATCH'])
@token_required
def update_room(room_id):
    room = _get_active_room(room_id)
    _require_host(room, 'edit this room')
    data = json_body()
    fields = {}
    if 'name' in data:
        fields['name'] = clean_text(data['name'], 'Room name', 80, required=True)
    if 'description' in data:
        fields['description'] = clean_text(data['description'], 'Description', 500)
    for key in ('is_private', 'enable_chat', 'enable_reactions'):
        if key in data:
            fields[key] = bool(data[key])
    if 'password' in data:  # omit the key to keep the current password
        pw = data['password']
        pw = clean_text(pw, 'Password', 128) if pw is not None else ''
        fields['password_hash'] = generate_password_hash(pw) if pw else None
    if not fields:
        raise ApiError('Nothing to update.', 400, 'validation_error')
    updated = public_room(Room.update_fields(room['room_id'], fields))
    _broadcast('room_updated', {'room_id': room['room_id'], 'room': {
        k: updated.get(k) for k in ('name', 'description', 'enable_chat', 'enable_reactions', 'is_private', 'password_required')
    }}, room['room_id'])
    return jsonify({'success': True, 'room': updated})


@room_bp.route('/<string:room_id>', methods=['DELETE'])
@token_required
def delete_room(room_id):
    room = _get_room_or_404(room_id)
    _require_host(room, 'close this room')
    updated = Room.deactivate_room(room['room_id'])
    _broadcast('room_closed', {'room_id': room['room_id'], 'message': 'The host has closed this room.'}, room['room_id'])
    return jsonify({'success': True, 'room': public_room(updated), 'message': 'Room closed'})


# ---------------------------------------------------------------------------
# Video selection
# ---------------------------------------------------------------------------

@room_bp.route('/videos/drive', methods=['GET'])
@token_required
def get_user_drive_videos():
    videos = _drive_call(lambda: drive_service.list_user_videos(g.current_user_id))
    return jsonify({'success': True, 'videos': videos, 'count': len(videos)})


def _apply_movie_source(room, movie_source):
    updated = public_room(Room.set_movie_source(room['room_id'], movie_source))
    _broadcast('video_changed', {'room_id': room['room_id'], 'movie_source': movie_source,
                                 'playback_state': updated['playback_state']}, room['room_id'])
    return updated


@room_bp.route('/<string:room_id>/video', methods=['POST'])
@token_required
def set_room_video(room_id):
    room = _get_active_room(room_id)
    _require_host(room, 'change the video')
    data = json_body()
    if str(data.get('type', '')).lower() in ('direct_link', 'directlink'):
        movie_source = {'type': 'direct_link', 'value': validate_video_url(data.get('value'))}
    else:
        if not data.get('video_id'):
            raise ApiError('Please choose a video.', 400, 'validation_error')
        movie_source = _drive_source(g.current_user_id, data['video_id'], data.get('video_name', ''))
    return jsonify({'success': True, 'room': _apply_movie_source(room, movie_source), 'message': 'Video updated'})


@room_bp.route('/<string:room_id>/playlist', methods=['POST'])
@token_required
def add_playlist_item(room_id):
    room = _get_active_room(room_id)
    _require_host(room, 'change the playlist')
    data = json_body()
    item_type = data.get('type')
    if item_type == 'google_drive':
        video_id = clean_text(data.get('video_id'), 'video_id', 200)
        if not video_id:
            raise ApiError('video_id is required for google_drive items', 400, 'validation_error')
        item = {'type': 'google_drive', 'video_id': video_id,
                'video_name': clean_text(data.get('video_name'), 'video_name', 300)}
    elif item_type == 'direct_link':
        item = {'type': 'direct_link', 'value': validate_video_url(data.get('value'))}
    else:
        raise ApiError("type must be 'google_drive' or 'direct_link'", 400, 'validation_error')
    if len(room.get('playlist', [])) >= 100:
        raise ApiError('The playlist is full (100 items).', 400, 'playlist_full')
    item.update(item_id=str(uuid.uuid4()), added_by=g.current_user_id, added_at=datetime.utcnow().isoformat())
    playlist = Room.push_playlist_item(room['room_id'], item)
    _broadcast('playlist_updated', {'room_id': room['room_id'], 'playlist': playlist}, room['room_id'])
    return jsonify({'success': True, 'playlist': playlist}), 201


@room_bp.route('/<string:room_id>/playlist/<string:item_id>', methods=['DELETE'])
@token_required
def remove_playlist_item(room_id, item_id):
    room = _get_active_room(room_id)
    _require_host(room, 'change the playlist')
    playlist = Room.pull_playlist_item(room['room_id'], item_id)
    _broadcast('playlist_updated', {'room_id': room['room_id'], 'playlist': playlist}, room['room_id'])
    return jsonify({'success': True, 'playlist': playlist})


@room_bp.route('/<string:room_id>/playlist/<string:item_id>/play', methods=['POST'])
@token_required
def play_playlist_item(room_id, item_id):
    room = _get_active_room(room_id)
    _require_host(room, 'change the video')
    item = next((i for i in room.get('playlist', []) if i.get('item_id') == item_id), None)
    if not item:
        raise ApiError('That playlist item no longer exists.', 404, 'playlist_item_not_found')
    if item['type'] == 'google_drive':
        if not _verify_drive_access(g.current_user_id, item.get('video_id')):
            raise ApiError('This video is no longer accessible on Google Drive. It may have been deleted, '
                           'unshared, or you may need to reconnect Google Drive.', 409, 'drive_file_unavailable')
        movie_source = {'type': 'google_drive', 'video_id': item['video_id'], 'video_name': item.get('video_name', '')}
    else:
        movie_source = {'type': 'direct_link', 'value': item.get('value')}
    return jsonify({'success': True, 'room': _apply_movie_source(room, movie_source)})


# ---------------------------------------------------------------------------
# Streaming (Google Drive videos are proxied with the *host's* credentials)
# ---------------------------------------------------------------------------

@room_bp.route('/<string:room_id>/stream-token', methods=['GET'])
@token_required
def get_stream_token(room_id):
    """A short-lived token that lets this user's <video> element stream the
    room's current Drive video. <video> can't send Authorization headers, so
    the token goes in the URL; it is scoped to one room and useless elsewhere."""
    room = _get_active_room(room_id)
    if not _is_member(room, g.current_user_id):
        raise ApiError('Join the room before streaming.', 403, 'not_in_room')
    token = encode_token({'room_id': room['room_id'], 'user_id': g.current_user_id},
                         settings.STREAM_TOKEN_EXPIRES_MIN, purpose=STREAM_PURPOSE)
    return jsonify({'success': True, 'token': token, 'expires_in': settings.STREAM_TOKEN_EXPIRES_MIN * 60})


@room_bp.route('/<string:room_id>/stream', methods=['GET'])
def stream_room_video(room_id):
    try:
        claims = decode_token(request.args.get('t') or '', purpose=STREAM_PURPOSE)
    except jwt.ExpiredSignatureError:
        return error_response('Your video link expired. Reload the page to continue watching.', 401, 'stream_token_expired')
    except jwt.InvalidTokenError:
        return error_response('Invalid video link. Reload the page.', 401, 'stream_token_invalid')

    room = Room.find_by_id(room_id)
    if not room or claims.get('room_id') != room['room_id']:
        return error_response('Invalid video link. Reload the page.', 401, 'stream_token_invalid')
    if not room.get('is_active', True):
        return error_response('This room has been closed by the host.', 410, 'room_closed')

    source = room.get('movie_source') or {}
    video_id = source.get('video_id') if source.get('type') == 'google_drive' else None
    if not video_id:
        return error_response('This room is not playing a Google Drive video.', 409, 'no_drive_video')
    requested = request.args.get('v')
    if requested and requested != video_id:
        return error_response('The host changed the video. Reloading…', 409, 'video_changed')

    host_id = room['host_id']
    viewer_is_host = str(claims.get('user_id')) == str(host_id)
    try:
        status, headers, generate = drive_service.open_stream(host_id, video_id, request.headers.get('Range'))
    except DriveNotConnected:
        msg = ('Connect your Google Drive to play this video.' if viewer_is_host
               else "The host's Google Drive is not connected, so this video can't play right now.")
        return error_response(msg, 409, 'host_drive_not_connected')
    except RefreshError:
        msg = ('Your Google Drive connection expired. Please reconnect Google Drive.' if viewer_is_host
               else "The host's Google Drive connection expired. Ask the host to reconnect Google Drive.")
        return error_response(msg, 409, 'host_drive_reauth_required')
    except DriveStreamError as e:
        return error_response(e.message, e.status, f'drive_{e.reason or "error"}')

    # Never let the browser treat proxied bytes as a document on our origin.
    upstream_type = (headers.get('Content-Type') or '').split(';')[0].strip().lower()
    headers['Content-Type'] = upstream_type if upstream_type.startswith('video/') else 'application/octet-stream'
    headers['X-Content-Type-Options'] = 'nosniff'
    headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
    headers['Cache-Control'] = 'private, no-store'
    return Response(stream_with_context(generate()), status=status, headers=headers, direct_passthrough=True)
