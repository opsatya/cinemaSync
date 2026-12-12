import threading
import time
from collections import defaultdict, deque
from functools import wraps
from urllib.parse import urlparse

from flask import request

from app.config import settings
from app.errors import ApiError, error_response


def get_allowed_origins():
    """Origins allowed for HTTP CORS and Socket.IO. In Docker/EC2 the browser
    talks to the same origin through Nginx, so this mainly matters for local
    Vite dev (5173) and for FRONTEND_URL."""
    origins = []
    if not settings.IS_PRODUCTION:
        origins += ['http://localhost:5173', 'http://127.0.0.1:5173']
    if settings.FRONTEND_URL:
        clean = settings.FRONTEND_URL
        origins.append(clean)
        if '://localhost' in clean:
            origins.append(clean.replace('://localhost', '://127.0.0.1', 1))
        elif '://127.0.0.1' in clean:
            origins.append(clean.replace('://127.0.0.1', '://localhost', 1))
    return list(dict.fromkeys(origins))


_ALL_LIMITERS = []


def reset_rate_limits():
    for limiter in _ALL_LIMITERS:
        limiter.reset()


class SlidingWindowLimiter:
    """In-memory limiter. Fine for the single gunicorn/eventlet worker this app
    runs with (Socket.IO needs a single worker without a message queue)."""

    def __init__(self, limit, per_seconds):
        self.limit = limit
        self.per = per_seconds
        self._hits = defaultdict(deque)
        self._lock = threading.Lock()
        _ALL_LIMITERS.append(self)

    def hit(self, key):
        """Record a hit; return True if the key is now over the limit."""
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] >= self.per:
                q.popleft()
            if len(q) >= self.limit:
                return True
            q.append(now)
            return False

    def reset(self):
        with self._lock:
            self._hits.clear()


def rate_limit(limit=100, per=60):
    """Per-client-IP limiter for HTTP routes. With TRUST_PROXY, ProxyFix makes
    request.remote_addr the real client IP instead of Nginx's."""
    limiter = SlidingWindowLimiter(limit, per)

    def decorator(f):
        @wraps(f)
        def wrapped(*args, **kwargs):
            if limiter.hit(request.remote_addr or 'unknown'):
                return error_response('Too many attempts. Please wait a minute and try again.', 429, 'rate_limited')
            return f(*args, **kwargs)
        wrapped.limiter = limiter
        return wrapped
    return decorator


def json_body():
    """Parsed JSON object body or ApiError(400)."""
    data = request.get_json(silent=True)
    if data is None:
        if request.get_data(cache=True):
            raise ApiError('Request body must be valid JSON.', 400, 'invalid_json')
        return {}
    if not isinstance(data, dict):
        raise ApiError('Request body must be a JSON object.', 400, 'invalid_json')
    return data


def clean_text(value, field, max_len, required=False):
    if value is None:
        value = ''
    if not isinstance(value, str):
        raise ApiError(f'{field} must be text.', 400, 'validation_error')
    value = value.strip()
    if required and not value:
        raise ApiError(f'{field} is required.', 400, 'validation_error')
    if len(value) > max_len:
        raise ApiError(f'{field} must be at most {max_len} characters.', 400, 'validation_error')
    return value


def validate_video_url(url):
    """Direct links are played by the viewer's browser, so only accept http(s)."""
    url = clean_text(url, 'Video URL', 2048, required=True)
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ApiError('Video URL must start with http:// or https://', 400, 'validation_error')
    return url
