import json
import logging
import sys
from datetime import datetime

from bson import ObjectId
from flask import Flask, jsonify
from flask.json.provider import JSONProvider
from flask_cors import CORS
from pymongo.errors import PyMongoError
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import settings
from app.errors import error_response, register_error_handlers
from app.firebase_admin import init_firebase
from app.models import init_db
from app.utils import get_allowed_origins

log = logging.getLogger('app')


class MongoJSONProvider(JSONProvider):
    """JSON that understands ObjectId and datetime."""

    def dumps(self, obj, **kwargs):
        return json.dumps(obj, default=self._default, **kwargs)

    def loads(self, s, **kwargs):
        return json.loads(s, **kwargs)

    @staticmethod
    def _default(o):
        if isinstance(o, ObjectId):
            return str(o)
        if isinstance(o, datetime):
            return o.isoformat()
        raise TypeError(f'Object of type {type(o).__name__} is not JSON serializable')


def configure_logging():
    root = logging.getLogger()
    if getattr(root, '_cinemasync_configured', False):
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s [%(name)s] %(message)s'))
    root.handlers = [handler]
    root.setLevel(settings.LOG_LEVEL)
    for noisy in ('googleapiclient.discovery_cache', 'urllib3', 'engineio', 'socketio', 'werkzeug'):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._cinemasync_configured = True


def create_app():
    configure_logging()

    if settings.IS_PRODUCTION:
        problems = settings.production_problems()
        if problems:
            for p in problems:
                log.critical('Config error: %s', p)
            raise RuntimeError('Refusing to start in production with unsafe configuration: ' + '; '.join(problems))

    app = Flask(__name__)
    app.config.update(
        SECRET_KEY=settings.SECRET_KEY,
        DEBUG=settings.DEBUG,
        TESTING=settings.TESTING,
        MAX_CONTENT_LENGTH=1 * 1024 * 1024,  # JSON bodies only; nothing is uploaded
    )
    app.json = MongoJSONProvider(app)
    app.url_map.strict_slashes = False

    if settings.TRUST_PROXY:
        # Makes request.remote_addr the real client IP (used by rate limiting).
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=settings.PROXY_HOPS, x_proto=1, x_host=0)

    CORS(app, resources={r'/api/*': {'origins': get_allowed_origins()}},
         supports_credentials=False, allow_headers=['Content-Type', 'Authorization'])

    register_error_handlers(app)

    @app.errorhandler(PyMongoError)
    def _db_down(err):
        log.error('Database error: %s', err)
        return error_response('Our database is temporarily unavailable. Please try again in a moment.',
                              503, 'database_unavailable')

    init_db()
    init_firebase()

    @app.route('/')
    def index():
        return jsonify({'success': True, 'message': 'CinemaSync backend is running', 'api': '/api'})

    @app.route('/health')
    def liveness():
        """Liveness only (process is up). /api/health also checks MongoDB."""
        return jsonify({'success': True, 'message': 'OK'})

    from app.auth_routes import auth_bp
    from app.google_oauth_routes import google_bp
    from app.room_routes import room_bp
    from app.routes import api_bp
    app.register_blueprint(api_bp)
    app.register_blueprint(room_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(google_bp)

    from app.socket_manager import init_socketio
    init_socketio(app)

    log.info('CinemaSync backend ready (env=%s)', settings.ENV)
    return app
