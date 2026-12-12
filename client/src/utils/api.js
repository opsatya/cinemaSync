// API client for CinemaSync.
//
// Every call goes through request(): it adds auth, applies a timeout, parses
// JSON safely (an Nginx 502 page is HTML, not JSON), and throws an ApiError
// whose `message` is safe to show to users and whose `code` lets the UI react
// (e.g. 'drive_not_connected' -> show "Connect Google Drive").

const API_BASE_URL = (() => {
  const envUrl = import.meta.env.VITE_API_BASE_URL;
  if (envUrl && typeof envUrl === 'string') return envUrl.replace(/\/$/, '');
  if (typeof window !== 'undefined' && window.location?.origin) {
    return `${window.location.origin}/api`;
  }
  return 'http://localhost:5000/api';
})();

const DEFAULT_TIMEOUT_MS = 15000;

export class ApiError extends Error {
  constructor(message, { status = 0, code = null } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

const STATUS_MESSAGES = {
  401: 'Your session has expired. Please sign in again.',
  403: 'You do not have permission to do that.',
  404: 'Not found.',
  413: 'That request is too large.',
  429: 'Too many requests. Please wait a moment and try again.',
  500: 'Something went wrong on our side. Please try again.',
  502: 'The server is not responding right now. Please try again in a minute.',
  503: 'The service is temporarily unavailable. Please try again in a minute.',
  504: 'The server took too long to respond. Please try again.',
};

// Lets AuthContext react when the backend says the session is no longer valid.
let onSessionInvalid = null;
export const setSessionInvalidHandler = (fn) => {
  onSessionInvalid = fn;
};

const SESSION_CODES = new Set(['session_expired', 'session_invalid', 'auth_required']);

export async function request(path, { method = 'GET', token, body, timeout = DEFAULT_TIMEOUT_MS, headers = {} } = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  const finalHeaders = { ...headers };
  if (body !== undefined) finalHeaders['Content-Type'] = 'application/json';
  if (token) finalHeaders.Authorization = `Bearer ${token}`;

  let response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers: finalHeaders,
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
    });
  } catch (err) {
    if (err?.name === 'AbortError') {
      throw new ApiError('The server took too long to respond. Please try again.', { code: 'timeout' });
    }
    throw new ApiError('Cannot reach the server. Check your internet connection and try again.', { code: 'network_error' });
  } finally {
    clearTimeout(timer);
  }

  let data = null;
  const text = await response.text();
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null; // HTML error page from a proxy, etc.
    }
  }

  if (!response.ok || (data && data.success === false)) {
    const code = data?.code || null;
    const message = data?.message || STATUS_MESSAGES[response.status] || `Request failed (${response.status}).`;
    if (response.status === 401 && token && SESSION_CODES.has(code) && onSessionInvalid) {
      onSessionInvalid(code);
    }
    throw new ApiError(message, { status: response.status, code });
  }
  return data || {};
}

// ---------------------------------------------------------------- auth / health

export const testBackendConnectivity = async () => {
  try {
    await request('/health', { timeout: 8000 });
    return true;
  } catch (err) {
    // 503 = API up but DB down: still reachable, the next call will say why.
    return err instanceof ApiError && err.status === 503;
  }
};

/** Exchange a Firebase ID token for the backend session JWT. */
export const exchangeToken = async (idToken) => {
  const data = await request('/auth/exchange', { method: 'POST', token: idToken, body: {} });
  if (!data.token) throw new ApiError('Sign-in failed: the server did not return a session.');
  return data.token;
};

// ---------------------------------------------------------------- Google Drive

export const getGoogleHealth = () => request('/google/health');

export const getGoogleAuthUrl = async (token, returnTo) => {
  const qs = returnTo ? `?return_to=${encodeURIComponent(returnTo)}` : '';
  return (await request(`/google/auth/url${qs}`, { token })).auth_url;
};

export const getGoogleTokensStatus = async (token) =>
  Boolean((await request('/google/tokens/status', { token, timeout: 10000 })).connected);

export const fetchDriveVideos = async (token) =>
  (await request('/rooms/videos/drive', { token, timeout: 30000 })).videos || [];

/** Human message for the ?drive=error&drive_error=<code> the OAuth callback appends. */
export const driveConnectErrorMessage = (code) => ({
  access_denied: 'Google Drive access was not granted. Please try again and click "Allow".',
  drive_permission_missing: 'Please tick the Google Drive permission on the consent screen so CinemaSync can read your videos.',
  state_invalid: 'The Google sign-in link expired. Please click "Connect Google Drive" again.',
  token_exchange_failed: 'Google sign-in failed. Please try connecting again.',
  token_storage_failed: 'We could not save your Google Drive connection. Please try again.',
  not_configured: 'Google Drive is not configured on the server. Please contact the administrator.',
}[code] || 'Connecting Google Drive failed. Please try again.');

// ---------------------------------------------------------------- rooms

export const fetchMyRooms = async (token) => (await request('/rooms/my-rooms', { token })).rooms || [];

export const createRoom = async (roomData, token) =>
  (await request('/rooms/', { method: 'POST', token, body: roomData })).room;

export const getRoomDetails = async (roomId, token) =>
  (await request(`/rooms/${encodeURIComponent(roomId)}`, { token })).room;

export const updateRoom = async (roomId, payload, token) =>
  (await request(`/rooms/${encodeURIComponent(roomId)}`, { method: 'PATCH', token, body: payload })).room;

export const deleteRoom = async (roomId, token) => {
  await request(`/rooms/${encodeURIComponent(roomId)}`, { method: 'DELETE', token });
  return true;
};

export const setRoomVideo = async (roomId, payload, token) =>
  (await request(`/rooms/${encodeURIComponent(roomId)}/video`, { method: 'POST', token, body: payload, timeout: 20000 })).room;

export const addPlaylistItem = async (roomId, payload, token) =>
  (await request(`/rooms/${encodeURIComponent(roomId)}/playlist`, { method: 'POST', token, body: payload })).playlist;

export const removePlaylistItem = async (roomId, itemId, token) =>
  (await request(`/rooms/${encodeURIComponent(roomId)}/playlist/${encodeURIComponent(itemId)}`, { method: 'DELETE', token })).playlist;

export const playPlaylistItem = async (roomId, itemId, token) =>
  (await request(`/rooms/${encodeURIComponent(roomId)}/playlist/${encodeURIComponent(itemId)}/play`, { method: 'POST', token, timeout: 20000 })).room;

// ---------------------------------------------------------------- streaming

export const getStreamToken = async (roomId, token) =>
  (await request(`/rooms/${encodeURIComponent(roomId)}/stream-token`, { token })).token;

/** URL for <video src>. `v` makes the URL change when the host switches videos. */
export const getRoomStreamUrl = (roomId, streamToken, videoId) =>
  `${API_BASE_URL}/rooms/${encodeURIComponent(roomId)}/stream?t=${encodeURIComponent(streamToken)}&v=${encodeURIComponent(videoId)}`;

/**
 * <video> only reports "error", never why. Ask the stream URL for 2 bytes to
 * learn the real reason (expired link, host's Drive disconnected, file deleted…).
 * Returns null when the stream itself is fine (so the problem is the file format).
 */
export const probeStreamError = async (url) => {
  try {
    const res = await fetch(url, { headers: { Range: 'bytes=0-1' } });
    if (res.ok) return null;
    const data = await res.json().catch(() => null);
    return { status: res.status, code: data?.code || null, message: data?.message || STATUS_MESSAGES[res.status] || 'The video could not be loaded.' };
  } catch {
    return { status: 0, code: 'network_error', message: 'Cannot reach the server to load the video. Check your connection.' };
  }
};
