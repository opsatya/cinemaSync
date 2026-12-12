import logging

from flask import Blueprint, jsonify

from app.auth_middleware import bearer_token, create_session_token
from app.errors import error_response
from app.firebase_admin import FirebaseNotConfigured, verify_firebase_token
from app.models import User
from app.utils import rate_limit

log = logging.getLogger(__name__)
auth_bp = Blueprint('auth', __name__, url_prefix='/api/auth')


@auth_bp.route('/exchange', methods=['POST'])
@rate_limit(limit=20, per=60)
def exchange_token():
    """Swap a Firebase ID token (Authorization: Bearer <idToken>) for a backend session JWT."""
    id_token = bearer_token()
    if not id_token:
        return error_response('Sign-in token is missing. Please sign in again.', 401, 'auth_required')

    try:
        decoded = verify_firebase_token(id_token)
    except FirebaseNotConfigured:
        return error_response('Sign-in is not configured on the server. Please contact the administrator.',
                              503, 'auth_not_configured')
    if not decoded or not decoded.get('uid'):
        return error_response('Your sign-in could not be verified. Please sign in again.', 401, 'firebase_token_invalid')

    user = {'user_id': decoded['uid'], 'name': decoded.get('name') or (decoded.get('email') or '').split('@')[0],
            'email': decoded.get('email')}
    User.upsert_user(user)  # best effort; login still works if this write fails
    token = create_session_token(user['user_id'], user['name'], user['email'])
    return jsonify({'success': True, 'token': token, 'user': user}), 200
