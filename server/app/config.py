"""Central configuration. Every module reads settings from here instead of
calling os.getenv() with its own (possibly different) default."""
import os

from dotenv import load_dotenv

load_dotenv()

_INSECURE_DEFAULTS = {'', 'your-secret-key', 'dev-key-for-development-only', 'changeme'}


def _bool(name, default=False):
    return os.getenv(name, str(default)).strip().lower() in ('1', 'true', 'yes', 'on')


def _int(name, default):
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


class Config:
    """Read once per process. Tests set env vars before importing the app."""

    def __init__(self):
        self.ENV = os.getenv('FLASK_ENV', 'development').strip().lower()
        self.IS_PRODUCTION = self.ENV == 'production'
        self.TESTING = self.ENV == 'testing'
        self.DEBUG = not self.IS_PRODUCTION and _bool('FLASK_DEBUG', False)
        self.LOG_LEVEL = os.getenv('LOG_LEVEL', 'INFO' if self.IS_PRODUCTION else 'DEBUG').upper()

        self.SECRET_KEY = os.getenv('SECRET_KEY', 'dev-key-for-development-only')
        self.JWT_SECRET = os.getenv('JWT_SECRET', 'your-secret-key')
        self.JWT_EXPIRES_MIN = _int('JWT_EXPIRES_MIN', 4320)  # 3 days
        self.STREAM_TOKEN_EXPIRES_MIN = _int('STREAM_TOKEN_EXPIRES_MIN', 720)  # 12 hours
        self.OAUTH_STATE_EXPIRES_MIN = 10

        self.MONGODB_URI = os.getenv('MONGODB_URI', 'mongodb://localhost:27017')
        self.MONGODB_DB_NAME = os.getenv('MONGODB_DB_NAME', 'cinemasync')

        self.FRONTEND_URL = (os.getenv('FRONTEND_URL') or '').rstrip('/')
        # Behind Nginx (Docker / EC2) the real client IP is in X-Forwarded-For.
        self.TRUST_PROXY = _bool('TRUST_PROXY', self.IS_PRODUCTION)
        # Number of proxies in front of gunicorn: 1 = container Nginx only (local
        # Docker), 2 = host Nginx (TLS on EC2) + container Nginx.
        self.PROXY_HOPS = max(1, _int('PROXY_HOPS', 1))

        self.FIREBASE_SERVICE_ACCOUNT_KEY = os.getenv('FIREBASE_SERVICE_ACCOUNT_KEY')

        self.GOOGLE_CLIENT_ID = os.getenv('GOOGLE_CLIENT_ID')
        self.GOOGLE_CLIENT_SECRET = os.getenv('GOOGLE_CLIENT_SECRET')
        self.GOOGLE_PROJECT_ID = os.getenv('GOOGLE_PROJECT_ID')
        self.GOOGLE_REDIRECT_URI = os.getenv('GOOGLE_REDIRECT_URI')
        self.OAUTH_SUCCESS_REDIRECT = os.getenv('OAUTH_SUCCESS_REDIRECT') or (
            f'{self.FRONTEND_URL}/create-room' if self.FRONTEND_URL else None
        )

        self.TOKENS_ENC_KEY = os.getenv('TOKENS_ENC_KEY')

    def google_oauth_missing(self):
        required = {
            'GOOGLE_CLIENT_ID': self.GOOGLE_CLIENT_ID,
            'GOOGLE_CLIENT_SECRET': self.GOOGLE_CLIENT_SECRET,
            'GOOGLE_REDIRECT_URI': self.GOOGLE_REDIRECT_URI,
        }
        return [k for k, v in required.items() if not v]

    def production_problems(self):
        """Settings that make a production deployment unsafe or broken."""
        problems = []
        if self.JWT_SECRET in _INSECURE_DEFAULTS or len(self.JWT_SECRET) < 32:
            problems.append('JWT_SECRET must be a random string of at least 32 characters')
        if self.SECRET_KEY in _INSECURE_DEFAULTS:
            problems.append('SECRET_KEY must be set')
        if not self.TOKENS_ENC_KEY:
            problems.append('TOKENS_ENC_KEY must be set (Google tokens are encrypted at rest)')
        if not self.FRONTEND_URL:
            problems.append('FRONTEND_URL must be set (e.g. https://cinemasync.example.com)')
        if not self.FIREBASE_SERVICE_ACCOUNT_KEY or not os.path.exists(self.FIREBASE_SERVICE_ACCOUNT_KEY):
            problems.append('FIREBASE_SERVICE_ACCOUNT_KEY must point to an existing service-account JSON file')
        return problems


settings = Config()


def reload_settings():
    """Re-read env vars (used by tests that monkeypatch the environment)."""
    global settings
    settings.__init__()
    return settings
