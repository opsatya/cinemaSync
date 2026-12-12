import logging
import os
import re
import uuid
from datetime import datetime

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError, PyMongoError
from werkzeug.security import check_password_hash, generate_password_hash

from app.config import settings

try:
    from cryptography.fernet import Fernet
except Exception:  # pragma: no cover - cryptography is a hard requirement
    Fernet = None

log = logging.getLogger(__name__)

client = None
db = None


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------

def redact_mongo_uri(uri):
    """mongodb+srv://user:pass@host -> mongodb+srv://***@host (never log passwords)."""
    return re.sub(r'(mongodb(?:\+srv)?://)[^@/]+@', r'\1***@', uri or '')


def ensure_indexes(database):
    try:
        database.rooms.create_index('room_id', unique=True)
        database.rooms.create_index('host_id')
        database.rooms.create_index('participants.user_id')
        database.rooms.create_index([('is_active', ASCENDING), ('is_private', ASCENDING), ('created_at', DESCENDING)])
        database.user_tokens.create_index([('user_id', ASCENDING), ('provider', ASCENDING)], unique=True)
        database.users.create_index('user_id', unique=True)
    except PyMongoError as e:
        log.warning('Could not ensure MongoDB indexes: %s', e)


def init_db():
    """Create the client and verify connectivity. Never raises: if MongoDB is
    down at boot the app still starts, /api/health reports 503, and requests
    get a clean 'database unavailable' error until it comes back."""
    global client, db
    log.info('Connecting to MongoDB %s (db=%s)', redact_mongo_uri(settings.MONGODB_URI), settings.MONGODB_DB_NAME)
    client = MongoClient(
        settings.MONGODB_URI,
        serverSelectionTimeoutMS=5000,
        connectTimeoutMS=5000,
        socketTimeoutMS=20000,
        retryWrites=True,
    )
    db = client[settings.MONGODB_DB_NAME]
    try:
        client.admin.command('ping')
        ensure_indexes(db)
        log.info('MongoDB connected')
        return True
    except PyMongoError as e:
        log.error('MongoDB is not reachable yet: %s', e)
        return False


def get_db():
    if db is None:
        init_db()
    return db


def ping_db():
    try:
        get_db().client.admin.command('ping')
        return True
    except Exception:
        return False


def serialize_document(doc):
    """Drop _id and turn datetimes into ISO strings, recursively."""
    if doc is None:
        return None

    def convert(value):
        if isinstance(value, datetime):
            return value.isoformat()
        if isinstance(value, dict):
            return {k: convert(v) for k, v in value.items() if k != '_id'}
        if isinstance(value, list):
            return [convert(v) for v in value]
        return value

    return convert(doc)


# ---------------------------------------------------------------------------
# Token encryption (Google OAuth tokens at rest)
# ---------------------------------------------------------------------------

def _get_fernet():
    key = os.getenv('TOKENS_ENC_KEY')
    if not key or Fernet is None:
        return None
    try:
        return Fernet(key.encode('utf-8'))
    except Exception:
        log.error('TOKENS_ENC_KEY is not a valid Fernet key')
        return None


def _encrypt_value(plain):
    f = _get_fernet()
    if plain is None or not f:
        return None
    return f.encrypt(plain.encode('utf-8')).decode('utf-8')


def _decrypt_value(token):
    f = _get_fernet()
    if not token or not f:
        return None
    try:
        return f.decrypt(token.encode('utf-8')).decode('utf-8')
    except Exception:
        log.error('Could not decrypt a stored Google token (was TOKENS_ENC_KEY changed?)')
        return None


class UserToken:
    collection_name = 'user_tokens'

    @staticmethod
    def get_collection():
        return get_db()[UserToken.collection_name]

    @staticmethod
    def save_tokens(user_id, provider, token_data):
        access_token = token_data.get('access_token')
        refresh_token = token_data.get('refresh_token')
        enc_access = _encrypt_value(access_token) if access_token else None
        enc_refresh = _encrypt_value(refresh_token) if refresh_token else None

        if (access_token or refresh_token) and not (enc_access or enc_refresh):
            if os.getenv('FLASK_ENV') == 'production':
                log.error('Refusing to store OAuth tokens in plaintext in production; set TOKENS_ENC_KEY')
                return False

        record = {
            'user_id': str(user_id),
            'provider': provider,
            'token_type': token_data.get('token_type'),
            'scope': token_data.get('scope'),
            'expiry': token_data.get('expiry'),
            'updated_at': datetime.utcnow(),
            'invalidated_at': None,
            'invalid_reason': None,
        }
        if enc_access or enc_refresh:
            record.update(access_token_enc=enc_access, refresh_token_enc=enc_refresh,
                          access_token=None, refresh_token=None)
        else:
            record.update(access_token=access_token, refresh_token=refresh_token,
                          access_token_enc=None, refresh_token_enc=None)
        try:
            UserToken.get_collection().update_one(
                {'user_id': str(user_id), 'provider': provider},
                {'$set': record, '$setOnInsert': {'created_at': datetime.utcnow()}},
                upsert=True,
            )
            return True
        except PyMongoError as e:
            log.error('Saving tokens for user %s failed: %s', user_id, e)
            return False

    @staticmethod
    def get_tokens(user_id, provider):
        """Decrypted token record or None. Raises PyMongoError if the DB is down
        (callers must not mistake an outage for 'not connected')."""
        doc = UserToken.get_collection().find_one({'user_id': str(user_id), 'provider': provider})
        result = serialize_document(doc)
        if not result:
            return None
        if result.get('access_token_enc'):
            result['access_token'] = _decrypt_value(result['access_token_enc'])
        if result.get('refresh_token_enc'):
            result['refresh_token'] = _decrypt_value(result['refresh_token_enc'])
        return result

    @staticmethod
    def is_connected(user_id, provider='google'):
        tokens = UserToken.get_tokens(user_id, provider) or {}
        return bool(tokens.get('refresh_token') or tokens.get('access_token'))

    @staticmethod
    def invalidate_tokens(user_id, provider, reason=None):
        try:
            result = UserToken.get_collection().update_one(
                {'user_id': str(user_id), 'provider': provider},
                {'$set': {
                    'access_token': None, 'refresh_token': None,
                    'access_token_enc': None, 'refresh_token_enc': None,
                    'invalidated_at': datetime.utcnow(), 'invalid_reason': reason,
                    'updated_at': datetime.utcnow(),
                }},
            )
            log.info('Google tokens invalidated for user %s (reason=%s)', user_id, reason)
            return result.matched_count > 0
        except PyMongoError as e:
            log.error('Invalidating tokens for user %s failed: %s', user_id, e)
            return False


class User:
    collection_name = 'users'

    @staticmethod
    def get_collection():
        return get_db()[User.collection_name]

    @staticmethod
    def upsert_user(user_data):
        now = datetime.utcnow()
        try:
            User.get_collection().update_one(
                {'user_id': user_data['user_id']},
                {'$set': {'name': user_data.get('name'), 'email': user_data.get('email'),
                          'updated_at': now, 'last_login': now},
                 '$setOnInsert': {'user_id': user_data['user_id'], 'created_at': now}},
                upsert=True,
            )
            return True
        except PyMongoError as e:
            log.error('Upserting user %s failed: %s', user_data.get('user_id'), e)
            return False


# ---------------------------------------------------------------------------
# Rooms
# ---------------------------------------------------------------------------

class Room:
    collection_name = 'rooms'
    DEFAULT_MAX_PARTICIPANTS = 20

    @staticmethod
    def get_collection():
        return get_db()[Room.collection_name]

    @staticmethod
    def create_room(data):
        if not data or 'host_id' not in data or 'movie_source' not in data:
            raise ValueError('host_id and movie_source are required')
        now = datetime.utcnow()
        host_id = str(data['host_id'])
        password = data.get('password')
        room = {
            'host_id': host_id,
            'host_name': data.get('host_name'),
            'name': data.get('name') or 'Movie Night',
            'description': data.get('description', ''),
            'movie_source': data['movie_source'],
            'password_hash': generate_password_hash(str(password)) if password else None,
            'is_private': bool(data.get('is_private', True)),
            'enable_chat': bool(data.get('enable_chat', True)),
            'enable_reactions': bool(data.get('enable_reactions', True)),
            'max_participants': int(data.get('max_participants') or Room.DEFAULT_MAX_PARTICIPANTS),
            'participants': [],
            'playback_state': {'is_playing': False, 'current_time': 0, 'last_updated': now},
            'playlist': [],
            'created_at': now,
            'updated_at': now,
            'is_active': True,
        }
        collection = Room.get_collection()
        for _ in range(5):
            room['room_id'] = uuid.uuid4().hex[:8].upper()
            try:
                collection.insert_one(dict(room))
                return serialize_document(room)
            except DuplicateKeyError:
                continue
        raise RuntimeError('Could not allocate a unique room id')

    @staticmethod
    def find_by_id(room_id):
        if not room_id:
            return None
        doc = Room.get_collection().find_one({'room_id': str(room_id).strip().upper()})
        return serialize_document(doc)

    @staticmethod
    def find_by_user_id(user_id, limit=100):
        uid = str(user_id)
        cursor = Room.get_collection().find(
            {'$or': [{'host_id': uid}, {'participants.user_id': uid}]}
        ).sort('updated_at', DESCENDING).limit(limit)
        return [serialize_document(d) for d in cursor]

    @staticmethod
    def get_active_rooms(limit=20, skip=0):
        cursor = Room.get_collection().find(
            {'is_active': True, 'is_private': False}
        ).sort('created_at', DESCENDING).skip(skip).limit(limit)
        return [serialize_document(d) for d in cursor]

    @staticmethod
    def check_password(room, password):
        if room.get('password_hash'):
            return bool(password) and check_password_hash(room['password_hash'], str(password))
        if room.get('password'):  # legacy plaintext documents
            return str(password or '').strip() == str(room['password']).strip()
        return True

    @staticmethod
    def add_participant(room_id, user_id, name=None):
        uid = str(user_id)
        room = Room.find_by_id(room_id)
        if not room:
            raise ValueError('Room not found')
        if any(str(p.get('user_id')) == uid for p in room.get('participants', [])):
            return room
        is_host = str(room.get('host_id')) == uid
        if not is_host and len(room.get('participants', [])) >= room.get('max_participants', Room.DEFAULT_MAX_PARTICIPANTS):
            raise ValueError('This room is full.')
        Room.get_collection().update_one(
            {'room_id': room['room_id'], 'participants.user_id': {'$ne': uid}},
            {'$push': {'participants': {'user_id': uid, 'name': name, 'is_host': is_host,
                                        'joined_at': datetime.utcnow()}}},
        )
        return Room.find_by_id(room['room_id'])

    @staticmethod
    def remove_participant(room_id, user_id):
        """Remove someone from the live participant list. Never deactivates the
        room: a host refreshing the page must be able to come straight back."""
        room = Room.find_by_id(room_id)
        if not room:
            raise ValueError('Room not found')
        Room.get_collection().update_one(
            {'room_id': room['room_id']},
            {'$pull': {'participants': {'user_id': str(user_id)}}},
        )
        return Room.find_by_id(room['room_id'])

    @staticmethod
    def update_playback_state(room_id, playback_state):
        state = {
            'is_playing': bool(playback_state.get('is_playing')),
            'current_time': float(playback_state.get('current_time') or 0),
            'last_updated': datetime.utcnow(),
        }
        result = Room.get_collection().update_one(
            {'room_id': str(room_id)},
            {'$set': {'playback_state': state, 'updated_at': datetime.utcnow()}},
        )
        if result.matched_count == 0:
            raise ValueError('Room not found')
        return state

    @staticmethod
    def update_fields(room_id, fields):
        fields = dict(fields)
        fields['updated_at'] = datetime.utcnow()
        Room.get_collection().update_one({'room_id': str(room_id)}, {'$set': fields})
        return Room.find_by_id(room_id)

    @staticmethod
    def set_movie_source(room_id, movie_source):
        """Switching video also resets playback to the start, paused."""
        return Room.update_fields(room_id, {
            'movie_source': movie_source,
            'playback_state': {'is_playing': False, 'current_time': 0, 'last_updated': datetime.utcnow()},
        })

    @staticmethod
    def push_playlist_item(room_id, item):
        Room.get_collection().update_one(
            {'room_id': str(room_id)},
            {'$push': {'playlist': item}, '$set': {'updated_at': datetime.utcnow()}},
        )
        return (Room.find_by_id(room_id) or {}).get('playlist', [])

    @staticmethod
    def pull_playlist_item(room_id, item_id):
        Room.get_collection().update_one(
            {'room_id': str(room_id)},
            {'$pull': {'playlist': {'item_id': item_id}}, '$set': {'updated_at': datetime.utcnow()}},
        )
        return (Room.find_by_id(room_id) or {}).get('playlist', [])

    @staticmethod
    def deactivate_room(room_id):
        room = Room.find_by_id(room_id)
        if not room:
            raise ValueError('Room not found')
        return Room.update_fields(room['room_id'], {'is_active': False, 'participants': []})


def effective_playback(playback_state):
    """Where the video is *now*: if it's playing, add the time elapsed since the
    last host update so late joiners land at the right spot."""
    state = dict(playback_state or {})
    current = float(state.get('current_time') or 0)
    if state.get('is_playing') and state.get('last_updated'):
        try:
            last = state['last_updated']
            if isinstance(last, str):
                last = datetime.fromisoformat(last)
            current += max(0.0, (datetime.utcnow() - last).total_seconds())
        except (TypeError, ValueError):
            pass
    state['current_time'] = round(current, 3)
    return state


def public_room(room):
    """Strip secrets and add derived fields before a room leaves the server."""
    if not room:
        return None
    out = {k: v for k, v in room.items() if k not in ('_id', 'password_hash', 'password')}
    out['password_required'] = bool(room.get('password_hash') or room.get('password'))
    out['playback_state'] = effective_playback(room.get('playback_state'))
    return out
