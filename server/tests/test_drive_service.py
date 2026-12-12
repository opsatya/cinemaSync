from datetime import datetime, timedelta

import pytest

import app.drive_service as drive_module
from app.drive_service import DriveNotConnected, DriveService, is_video_file


def test_is_video_file_uses_mime_then_extension():
    assert is_video_file('video/mp4', 'a.bin')
    assert is_video_file('application/octet-stream', 'movie.MKV')
    assert not is_video_file('image/png', 'photo.png')


def test_user_credentials_raises_when_not_connected(monkeypatch):
    from app.models import UserToken
    monkeypatch.setattr(UserToken, 'get_tokens', lambda user_id, provider: None)
    with pytest.raises(DriveNotConnected):
        DriveService().user_credentials('user-1')


def test_user_credentials_parses_expiry_refreshes_and_caches(monkeypatch):
    from app.models import UserToken

    expired_iso = (datetime.utcnow() - timedelta(hours=1)).isoformat() + 'Z'
    lookups = []

    def fake_get_tokens(user_id, provider):
        lookups.append(user_id)
        return {'access_token': 'old-access', 'refresh_token': 'refresh-123', 'expiry': expired_iso}

    monkeypatch.setattr(UserToken, 'get_tokens', fake_get_tokens)
    saved_calls = []
    monkeypatch.setattr(UserToken, 'save_tokens',
                        lambda user_id, provider, data: saved_calls.append(data) or True)

    def fake_refresh(self, request):
        self.token = 'new-access'
        self.expiry = datetime.utcnow() + timedelta(hours=1)

    monkeypatch.setattr(drive_module.Credentials, 'refresh', fake_refresh)

    ds = DriveService()
    creds = ds.user_credentials('user-1')
    assert creds.token == 'new-access'
    assert saved_calls[0]['access_token'] == 'new-access'

    # Second call (e.g. the next video Range request) reuses cached creds.
    assert ds.user_credentials('user-1') is creds
    assert lookups == ['user-1']


def test_revoked_refresh_token_invalidates_stored_tokens(monkeypatch):
    from google.auth.exceptions import RefreshError
    from app.models import UserToken

    monkeypatch.setattr(UserToken, 'get_tokens', lambda user_id, provider: {
        'access_token': None, 'refresh_token': 'revoked', 'expiry': None})
    invalidated = []
    monkeypatch.setattr(UserToken, 'invalidate_tokens',
                        lambda user_id, provider, reason=None: invalidated.append(reason) or True)

    def boom(self, request):
        raise RefreshError('invalid_grant: Token has been expired or revoked.')

    monkeypatch.setattr(drive_module.Credentials, 'refresh', boom)
    with pytest.raises(RefreshError):
        DriveService().user_credentials('user-1')
    assert invalidated == ['invalid_grant']
