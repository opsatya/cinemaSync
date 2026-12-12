import { io } from 'socket.io-client';

// Same origin by default: Vite proxies /socket.io in dev, Nginx does in Docker/EC2.
const resolveSocketUrl = () => {
  if (import.meta.env.VITE_SOCKET_URL) return import.meta.env.VITE_SOCKET_URL;
  if (import.meta.env.VITE_API_BASE_URL) {
    try {
      return new URL(import.meta.env.VITE_API_BASE_URL).origin;
    } catch {
      /* fall through to same-origin */
    }
  }
  return typeof window !== 'undefined' ? window.location.origin : 'http://localhost:5000';
};

export const socket = io(resolveSocketUrl(), {
  autoConnect: false,
  path: '/socket.io',
  transports: ['websocket', 'polling'],
  reconnection: true,
  reconnectionDelay: 1000,
  reconnectionDelayMax: 10000,
  timeout: 20000,
});
