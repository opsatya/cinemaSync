# eventlet.monkey_patch() must run before Flask, pymongo, requests, etc. are
# imported, or they keep un-patched (blocking) socket/threading references.
import eventlet

eventlet.monkey_patch()

import os  # noqa: E402

from app import create_app  # noqa: E402
from app.socket_manager import socketio  # noqa: E402

app = create_app()

if __name__ == '__main__':
    # Local development only. Production runs gunicorn with one eventlet worker
    # (see Dockerfile). socketio.run uses eventlet's WSGI server, which supports WebSockets.
    socketio.run(
        app,
        host=os.getenv('HOST', '127.0.0.1'),
        port=int(os.getenv('PORT', '5000')),
        debug=os.getenv('FLASK_DEBUG', 'false').lower() == 'true',
        use_reloader=False,
    )
