"""One error shape for the whole API: {"success": false, "message": ..., "code": ...}.

Routes raise ApiError for expected failures (validation, not found, forbidden).
Anything else is logged with its traceback and returned as a generic 500 so
internal details never leak to the browser."""
import logging

from flask import jsonify
from werkzeug.exceptions import HTTPException

log = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(self, message, status=400, code=None):
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def error_response(message, status=400, code=None, **extra):
    body = {'success': False, 'message': message}
    if code:
        body['code'] = code
    body.update(extra)
    return jsonify(body), status


_HTTP_MESSAGES = {
    400: 'Bad request.',
    401: 'Please sign in to continue.',
    403: 'You do not have permission to do that.',
    404: 'Not found.',
    405: 'Method not allowed.',
    413: 'Request is too large.',
    429: 'Too many requests. Please slow down and try again shortly.',
}


def register_error_handlers(app):
    @app.errorhandler(ApiError)
    def _api_error(err):
        return error_response(err.message, err.status, err.code)

    @app.errorhandler(HTTPException)
    def _http_error(err):
        return error_response(_HTTP_MESSAGES.get(err.code, err.name), err.code)

    @app.errorhandler(Exception)
    def _unhandled(err):
        log.exception('Unhandled error: %s', err)
        return error_response('Something went wrong on our side. Please try again.', 500, 'server_error')
