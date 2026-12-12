import logging
import os

import firebase_admin
from firebase_admin import auth, credentials

from app.config import settings

log = logging.getLogger(__name__)


class FirebaseNotConfigured(Exception):
    pass


def init_firebase():
    """Initialise the Firebase Admin SDK (used only to verify ID tokens)."""
    if firebase_admin._apps:
        return True
    path = settings.FIREBASE_SERVICE_ACCOUNT_KEY
    if not path or not os.path.exists(path):
        log.error('Firebase Admin SDK not initialised: FIREBASE_SERVICE_ACCOUNT_KEY is missing or the file does not exist')
        return False
    try:
        firebase_admin.initialize_app(credentials.Certificate(path))
        log.info('Firebase Admin SDK initialised')
        return True
    except Exception as e:
        log.error('Firebase Admin SDK failed to initialise: %s', e)
        return False


def verify_firebase_token(id_token):
    """Decoded claims, or None if the token is invalid/expired.
    Raises FirebaseNotConfigured if the SDK could not be initialised."""
    if not firebase_admin._apps and not init_firebase():
        raise FirebaseNotConfigured()
    try:
        return auth.verify_id_token(id_token)
    except Exception as e:
        log.info('Rejected Firebase ID token: %s', type(e).__name__)
        return None
