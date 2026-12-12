from datetime import datetime, timezone

from flask import Blueprint, jsonify

from app.config import settings
from app.drive_service import drive_service  # noqa: F401  (re-exported for tests/other modules)
from app.models import ping_db

api_bp = Blueprint('api', __name__, url_prefix='/api')


@api_bp.route('/', methods=['GET'])
def index():
    return jsonify({'success': True, 'message': 'CinemaSync API is running'})


@api_bp.route('/health', methods=['GET'])
def health():
    """Readiness check: is the API up *and* can it reach MongoDB?
    Returns 503 when the database is down so monitors/load balancers notice."""
    db_ok = ping_db()
    body = {
        'success': db_ok,
        'status': 'ok' if db_ok else 'degraded',
        'database': 'ok' if db_ok else 'unreachable',
        'google_oauth_configured': not settings.google_oauth_missing(),
        'timestamp': datetime.now(timezone.utc).isoformat(),
    }
    if not db_ok:
        body['message'] = 'Database is unreachable.'
    return jsonify(body), (200 if db_ok else 503)
