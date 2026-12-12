"""Google Drive access using each host's own OAuth tokens.

Viewers never need Google accounts: the room's stream endpoint reads the
host's file with the host's credentials and proxies the bytes."""
import logging
import os
import threading
from datetime import datetime, timezone

from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.config import settings
from app.errors import ApiError

log = logging.getLogger(__name__)

# Must equal the scopes requested in the OAuth flow: asking Google to refresh
# with *more* scopes than the user granted fails with invalid_scope.
DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive.readonly']
VIDEO_EXTENSIONS = {'.mp4', '.m4v', '.webm', '.mov', '.mkv', '.avi', '.wmv', '.flv', '.3gp', '.ts', '.ogv', '.mpg', '.mpeg'}
STREAM_CHUNK_SIZE = 256 * 1024


class DriveNotConnected(Exception):
    """User has no usable Google tokens stored."""


class DriveStreamError(Exception):
    def __init__(self, status, reason, message):
        super().__init__(message)
        self.status = status
        self.reason = reason
        self.message = message


def is_video_file(mime_type, name):
    if mime_type and mime_type.startswith('video/'):
        return True
    return os.path.splitext((name or '').lower())[1] in VIDEO_EXTENSIONS


def _parse_expiry(value):
    """ISO string / datetime -> naive UTC datetime (what google-auth expects)."""
    if not value:
        return None
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except (TypeError, ValueError):
        return None


class DriveService:
    def __init__(self):
        self._creds = {}  # user_id -> Credentials (reused across Range requests)
        self._lock = threading.Lock()

    # ----- credentials -------------------------------------------------------

    def forget_user(self, user_id):
        with self._lock:
            self._creds.pop(str(user_id), None)

    def user_credentials(self, user_id):
        """Valid OAuth credentials for a user, refreshing (and persisting) when
        expired. Raises DriveNotConnected or RefreshError (token revoked)."""
        from app.models import UserToken

        uid = str(user_id)
        with self._lock:
            cached = self._creds.get(uid)
        if cached is not None and cached.valid:
            return cached

        record = UserToken.get_tokens(uid, 'google')
        if not record or not (record.get('refresh_token') or record.get('access_token')):
            raise DriveNotConnected(uid)

        creds = Credentials(
            token=record.get('access_token'),
            refresh_token=record.get('refresh_token'),
            token_uri='https://oauth2.googleapis.com/token',
            client_id=settings.GOOGLE_CLIENT_ID,
            client_secret=settings.GOOGLE_CLIENT_SECRET,
            scopes=DRIVE_SCOPES,
            expiry=_parse_expiry(record.get('expiry')),
        )
        if not creds.valid:
            if not creds.refresh_token:
                raise DriveNotConnected(uid)
            try:
                creds.refresh(Request())
            except RefreshError as e:
                reason = 'invalid_grant' if 'invalid_grant' in str(e).lower() else 'refresh_error'
                UserToken.invalidate_tokens(uid, 'google', reason=reason)
                self.forget_user(uid)
                raise
            UserToken.save_tokens(uid, 'google', {
                'access_token': creds.token,
                'refresh_token': creds.refresh_token,
                'token_type': 'Bearer',
                'scope': ' '.join(DRIVE_SCOPES),
                'expiry': creds.expiry.isoformat() if creds.expiry else None,
            })
        with self._lock:
            self._creds[uid] = creds
        return creds

    def user_service(self, user_id):
        return build('drive', 'v3', credentials=self.user_credentials(user_id), cache_discovery=False)

    # ----- listing / metadata -------------------------------------------------

    def list_user_videos(self, user_id, max_items=500):
        svc = self.user_service(user_id)
        videos, page_token = [], None
        try:
            while len(videos) < max_items:
                result = svc.files().list(
                    q="mimeType contains 'video/' and trashed = false",
                    fields='nextPageToken, files(id, name, mimeType, size, modifiedTime, thumbnailLink)',
                    pageSize=200,
                    pageToken=page_token,
                    spaces='drive',
                    orderBy='modifiedTime desc',
                ).execute()
                for f in result.get('files', []):
                    if is_video_file(f.get('mimeType'), f.get('name')):
                        videos.append({
                            'id': f['id'], 'name': f.get('name'), 'mimeType': f.get('mimeType'),
                            'size': f.get('size'), 'modifiedTime': f.get('modifiedTime'),
                            'thumbnailLink': f.get('thumbnailLink'), 'type': 'video',
                        })
                page_token = result.get('nextPageToken')
                if not page_token:
                    break
        except HttpError as e:
            log.warning('Drive list failed for user %s: %s', user_id, e)
            raise ApiError('Google Drive did not return your videos. Please try again.', 502, 'drive_error')
        return videos[:max_items]

    def get_user_file(self, user_id, file_id):
        """Metadata for a file the user can read, or None if it isn't accessible."""
        try:
            return self.user_service(user_id).files().get(
                fileId=file_id, fields='id, name, mimeType, size', supportsAllDrives=True,
            ).execute()
        except HttpError as e:
            if e.resp.status in (403, 404):
                return None
            raise ApiError('Could not reach Google Drive. Please try again.', 502, 'drive_error')

    # ----- streaming ---------------------------------------------------------

    def open_stream(self, user_id, file_id, range_header=None):
        """Open a streaming GET to Drive (Range passed through untouched).
        Returns (status, headers, generator). Raises DriveStreamError,
        DriveNotConnected or RefreshError."""
        creds = self.user_credentials(user_id)
        session = AuthorizedSession(creds)
        headers = {'Range': range_header} if range_header else {}
        try:
            upstream = session.get(
                f'https://www.googleapis.com/drive/v3/files/{file_id}',
                params={'alt': 'media', 'supportsAllDrives': 'true'},
                headers=headers, stream=True, timeout=(10, 60),
            )
        except (TransportError, OSError) as e:
            session.close()
            log.warning('Drive stream connection failed: %s', e)
            raise DriveStreamError(502, 'network', 'Could not reach Google Drive. Please try again.')

        if upstream.status_code >= 400:
            status = upstream.status_code
            try:
                body = upstream.json()
                reason = (body.get('error', {}).get('errors') or [{}])[0].get('reason', '')
            except Exception:
                reason = ''
            upstream.close()
            session.close()
            if status == 401:
                self.forget_user(user_id)
                raise RefreshError('Drive returned 401')
            if status == 404:
                raise DriveStreamError(404, 'not_found', 'This video is no longer in the host\'s Google Drive (it may have been deleted or moved).')
            if status == 416:
                raise DriveStreamError(416, 'range', 'Requested range not satisfiable.')
            if status == 403 and 'quota' in reason.lower():
                raise DriveStreamError(429, reason, 'Google Drive download limit reached for this file. Please try again later.')
            if status == 403:
                raise DriveStreamError(403, reason or 'forbidden', 'The host\'s Google account can no longer access this video.')
            raise DriveStreamError(502, reason or 'upstream', 'Google Drive returned an error while streaming. Please try again.')

        out_headers = {}
        for name in ('Content-Type', 'Content-Length', 'Content-Range', 'Accept-Ranges'):
            if upstream.headers.get(name):
                out_headers[name] = upstream.headers[name]
        out_headers.setdefault('Accept-Ranges', 'bytes')

        def generate():
            try:
                for chunk in upstream.iter_content(chunk_size=STREAM_CHUNK_SIZE):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()
                session.close()

        return upstream.status_code, out_headers, generate


drive_service = DriveService()
