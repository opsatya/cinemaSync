# CinemaSync

Watch movies together in real time. The host picks a video from their own Google Drive (or pastes a direct video link). Everyone in the room sees the same moment, chats and sends reactions.

> **Deploying or running locally? Read [DEPLOYMENT.md](DEPLOYMENT.md).** It is a step-by-step guide covering local Docker and dev setup, AWS EC2, MongoDB Atlas, the domain and HTTPS, Google OAuth, Firebase, and troubleshooting.

## Features
- Rooms: public or private, optional password, up to 20 people, shareable room code
- Video from the host's Google Drive (streamed through the backend with the host's permission, so viewers don't need Google), or from a direct `http(s)` link
- Host-controlled sync: play, pause and seek are mirrored to everyone. Late joiners start at the current position, and drifting viewers are corrected automatically
- Chat, emoji reactions, playlist
- Clear error messages for common problems: expired Drive connection, wrong password, closed room, unsupported video format, server unreachable, and so on

## Stack
| Part | Tech |
|---|---|
| Frontend | React 18 + Vite + MUI, Socket.IO client, Firebase Auth (Email/Google) |
| Backend | Python 3.11, Flask + Flask-SocketIO, gunicorn with one eventlet worker |
| Data | MongoDB (Atlas in production). Google tokens are encrypted at rest |
| Deploy | Docker Compose (frontend Nginx + backend) behind host Nginx and Let's Encrypt on EC2 |

## Repository layout
```
client/                 React app (+ Dockerfile, nginx-spa.conf)
server/app/
  __init__.py           app factory, CORS, proxy, error handlers
  config.py             all env settings + production safety checks
  auth_routes.py        Firebase ID token -> backend session JWT
  google_oauth_routes.py  Connect Google Drive (OAuth)
  room_routes.py        rooms, video, playlist, room-scoped Drive stream
  socket_manager.py     join/leave, playback sync, chat, reactions
  drive_service.py      per-user Drive client + streaming proxy
  models.py             MongoDB access (rooms, users, tokens)
compose.yaml            local + production stack
deploy/                 host Nginx config, update script
```

## Quick start (Docker)
```bash
cp .env.example .env                                # Firebase web config
cp server/.env.docker.example server/.env.docker    # backend secrets (see comments)
# put Firebase service-account JSON at server/credentials/firebase-service-account.json
docker compose up -d --build
open http://localhost:8080
```
For local dev with hot reload, see DEPLOYMENT.md §14.

## Tests
```bash
cd server && pip install -r requirements-dev.txt && pytest -q   # uses mongomock, no DB needed
cd client && npm ci && npm test && npm run lint && npm run build
```

## Main API (all JSON errors look like `{ "success": false, "message": "...", "code": "..." }`)
| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | DB status (503 when degraded) |
| POST | `/api/auth/exchange` | Firebase ID token -> session JWT |
| GET | `/api/google/auth/url` | Start "Connect Google Drive" |
| GET | `/api/rooms/videos/drive` | Your Drive videos |
| POST | `/api/rooms/` | Create room |
| GET/PATCH/DELETE | `/api/rooms/:id` | Details / edit / close (host) |
| POST | `/api/rooms/:id/join` | Join (password if needed) |
| POST | `/api/rooms/:id/video` | Change video (host) |
| GET | `/api/rooms/:id/stream-token` | Short-lived token for `<video src>` (members only) |
| GET | `/api/rooms/:id/stream?t=…` | Drive video bytes (Range supported) |

Socket.IO events: `join_room` (ack), `room_joined`, `user_joined`/`user_left`, `update_playback` (host, ack), `playback_updated`, `video_changed`, `room_updated`, `room_closed`, `chat_message`/`new_chat_message`, `reaction`/`new_reaction`.

## Known limits
- One backend process (Socket.IO state lives in memory). Scaling out needs a message queue (Redis) and sticky sessions.
- While the Google OAuth app is in **Testing** mode, Drive connections expire every 7 days and only listed test users can connect.
- Video traffic goes through the server, so AWS data-transfer costs grow with viewers.
- Browsers only play some formats. MP4 (H.264 + AAC) is the safe choice.
