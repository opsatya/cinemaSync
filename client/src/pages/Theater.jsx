import { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import { useNavigate, useParams, useSearchParams } from 'react-router-dom';
import {
  Box, Container, Grid, Typography, Paper, IconButton, Tooltip, Drawer, useTheme, useMediaQuery,
  Fab, Button, Dialog, DialogTitle, DialogContent, DialogActions, CircularProgress, Alert, Snackbar, TextField,
} from '@mui/material';
import {
  PlayArrow, Pause, VolumeUp, VolumeOff, Chat as ChatIcon, PeopleAlt, Share as ShareIcon, Fullscreen, Close, Movie,
} from '@mui/icons-material';
import { AnimatePresence, motion } from 'framer-motion';

import { useAuth } from '../context/AuthContext';
import { socket } from '../context/socket';
import {
  getRoomDetails, getStreamToken, getRoomStreamUrl, setRoomVideo, addPlaylistItem, removePlaylistItem,
  playPlaylistItem, driveConnectErrorMessage,
} from '../utils/api';
import { isDirectLinkType, isGoogleDriveType } from '../utils/movieSource';
import VideoPlayer from '../components/theater/VideoPlayer';
import ChatPanel from '../components/chat/ChatPanel';
import UserList from '../components/theater/UserList';
import PlaylistPanel from '../components/playlist/PlaylistPanel';
import MovieBrowser from '../components/movies/MovieBrowser';

const HEARTBEAT_MS = 5000;
const JOIN_TIMEOUT_MS = 12000;
const REACTIONS = ['😀', '😂', '👍', '❤️', '🔥', '🍿'];
const FATAL_JOIN_CODES = new Set(['room_not_found', 'room_closed', 'room_full']);

const syncFrom = (playback) => ({ time: Number(playback?.current_time) || 0, receivedAt: performance.now() });
const TOKEN_REFRESH_COOLDOWN_MS = 30000;

const Theater = () => {
  const { roomId: rawRoomId } = useParams();
  const roomId = (rawRoomId || '').toUpperCase();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const theme = useTheme();
  const isMobile = useMediaQuery(theme.breakpoints.down('md'));
  const { currentUser, backendToken, refreshBackendToken } = useAuth();

  const [room, setRoom] = useState(null);
  const [users, setUsers] = useState([]);
  const [messages, setMessages] = useState([]);
  // loading | connecting | needs_password | joining | joined
  const [status, setStatus] = useState('loading');
  const [fatal, setFatal] = useState(null);
  const [toast, setToast] = useState(null);
  const [reconnecting, setReconnecting] = useState(false);

  const [isPlaying, setIsPlaying] = useState(false);
  const [sync, setSync] = useState(null);
  const [isMuted, setIsMuted] = useState(false);
  const [streamToken, setStreamToken] = useState(null);

  const [password, setPassword] = useState('');
  const [passwordError, setPasswordError] = useState('');
  const [showChat, setShowChat] = useState(!isMobile);
  const [showUsers, setShowUsers] = useState(false);
  const [browser, setBrowser] = useState(null); // null | 'change' | 'addToPlaylist'
  const [reaction, setReaction] = useState(null);

  const playerRef = useRef(null);
  // Remember a room password for this browser tab so a refresh doesn't re-prompt.
  const pwKey = `cinemasync-room-pw-${roomId}`;
  const passwordRef = useRef(sessionStorage.getItem(pwKey) || '');
  const statusRef = useRef(status);
  const joinTimer = useRef(null);
  const loadedRef = useRef(false);
  const lastRefreshRef = useRef(0);
  const tokenRef = useRef(backendToken);
  const roomRef = useRef(room);
  statusRef.current = status;
  roomRef.current = room;

  const isHost = Boolean(room && currentUser && String(room.host_id) === String(currentUser.uid));
  const source = room?.movie_source || {};
  const driveVideoId = isGoogleDriveType(source.type) ? source.video_id : null;
  const directUrl = isDirectLinkType(source.type) ? source.value : null;
  const joined = status === 'joined';

  const notify = useCallback((message, severity = 'error') => setToast({ message, severity, key: Date.now() }), []);

  // Messages from the Google OAuth redirect (?drive=connected / ?drive=error).
  useEffect(() => {
    const drive = searchParams.get('drive');
    if (!drive) return;
    if (drive === 'connected') notify('Google Drive connected.', 'success');
    else notify(driveConnectErrorMessage(searchParams.get('drive_error')));
    setSearchParams({}, { replace: true });
  }, [searchParams, setSearchParams, notify]);

  // 1) Load room details over HTTP once (gives clean 404/closed errors before sockets).
  //    A refreshed session token must not reload the room and tear down the player.
  useEffect(() => {
    if (!backendToken || loadedRef.current) return undefined;
    let cancelled = false;
    getRoomDetails(roomId, backendToken)
      .then((details) => {
        if (cancelled) return;
        loadedRef.current = true;
        if (details.is_active === false) {
          setFatal({ title: 'Room closed', message: 'This room has been closed by the host.' });
          return;
        }
        setRoom(details);
        setStatus('connecting');
      })
      .catch((err) => {
        if (cancelled) return;
        setFatal({
          title: err.code === 'room_not_found' ? 'Room not found' : 'Could not open this room',
          message: err.message,
          retry: err.code !== 'room_not_found',
        });
      });
    return () => { cancelled = true; };
  }, [roomId, backendToken]);

  const applyJoinedRoom = useCallback((data) => {
    const r = data.room;
    clearTimeout(joinTimer.current);
    setRoom((prev) => ({ ...(prev || {}), ...r }));
    setUsers(r.participants || []);
    setIsPlaying(Boolean(r.playback_state?.is_playing));
    setSync(syncFrom(r.playback_state));
    setPasswordError('');
    setStatus('joined');
    if (passwordRef.current) sessionStorage.setItem(pwKey, passwordRef.current);
  }, [pwKey]);

  const emitJoin = useCallback(() => {
    if (!socket.connected) return;
    const payload = { room_id: roomId };
    if (passwordRef.current) payload.password = passwordRef.current;
    setStatus((s) => (s === 'joined' ? s : 'joining'));
    clearTimeout(joinTimer.current);
    joinTimer.current = setTimeout(() => {
      if (statusRef.current === 'joining') {
        setStatus('connecting');
        notify('Joining is taking longer than usual. Retrying…', 'warning');
        emitJoin();
      }
    }, JOIN_TIMEOUT_MS);
    socket.emit('join_room', payload, (ack) => {
      if (!ack?.error) return; // success arrives as 'room_joined'
      clearTimeout(joinTimer.current);
      if (ack.code === 'invalid_password' || ack.code === 'rate_limited') {
        sessionStorage.removeItem(pwKey);
        setPasswordError(ack.code === 'invalid_password' && passwordRef.current ? 'Incorrect password. Please try again.' : (ack.code === 'rate_limited' ? ack.error : ''));
        setStatus('needs_password');
      } else if (FATAL_JOIN_CODES.has(ack.code)) {
        setFatal({ title: ack.code === 'room_full' ? 'Room is full' : 'Room unavailable', message: ack.error });
      } else {
        setFatal({ title: 'Could not join the room', message: ack.error, retry: true });
      }
    });
  }, [roomId, notify, pwKey]);

  const hasRoom = Boolean(room?.room_id);

  // A new session token only matters for the *next* socket handshake; an open
  // socket stays as it is. Reconnect if we were rejected for an old token.
  useEffect(() => {
    tokenRef.current = backendToken;
    socket.auth = { token: backendToken };
    if (backendToken && hasRoom && !fatal && !socket.connected) socket.connect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [backendToken]);

  // 2) Socket connection + room events.
  useEffect(() => {
    if (!hasRoom || !tokenRef.current || fatal) return undefined;
    socket.auth = { token: tokenRef.current };

    const onConnect = () => {
      setReconnecting(false);
      const r = roomRef.current || {};
      if (r.password_required && !passwordRef.current && String(r.host_id) !== String(currentUser?.uid)) {
        setStatus('needs_password');
      } else {
        emitJoin();
      }
    };
    const onDisconnect = (reason) => {
      if (reason !== 'io client disconnect') {
        setReconnecting(true);
        setStatus((s) => (s === 'joined' ? 'connecting' : s));
      }
    };
    const onConnectError = async (err) => {
      setReconnecting(true);
      // Network/transport errors: socket.io keeps retrying on its own.
      // 'session_invalid': the server rejected our JWT -> get a fresh one (rarely).
      if (err?.message !== 'session_invalid') return;
      const now = Date.now();
      if (now - lastRefreshRef.current < TOKEN_REFRESH_COOLDOWN_MS) return;
      lastRefreshRef.current = now;
      try { await refreshBackendToken(); } catch { /* AuthContext handles sign-out */ }
    };
    const onUsers = (data) => setUsers(data.participants || []);
    const onPlayback = ({ playback_state: ps }) => {
      setIsPlaying(Boolean(ps.is_playing));
      setSync(syncFrom(ps));
    };
    const onVideoChanged = ({ movie_source: ms, playback_state: ps }) => {
      setRoom((prev) => ({ ...(prev || {}), movie_source: ms }));
      setIsPlaying(false);
      setSync(syncFrom(ps || { current_time: 0 }));
      notify(`Now playing: ${ms?.video_name || 'a new video'}`, 'info');
    };
    const onPlaylist = ({ playlist }) => setRoom((prev) => ({ ...(prev || {}), playlist: playlist || [] }));
    const onRoomUpdated = ({ room: patch }) => setRoom((prev) => ({ ...(prev || {}), ...patch }));
    const onRoomClosed = ({ message }) => setFatal({ title: 'Room closed', message: message || 'The host has closed this room.' });
    const onChat = (msg) => setMessages((prev) => [...prev.slice(-199), msg]);
    const onReaction = (data) => {
      setReaction({ emoji: data.reaction, key: Date.now() });
      setTimeout(() => setReaction(null), 1800);
    };
    const onServerError = (err) => {
      // Join problems are handled via the join ack; everything else is a toast.
      if (['invalid_password', 'room_not_found', 'room_closed', 'room_full'].includes(err?.code)) return;
      if (err?.code === 'not_in_room') { emitJoin(); return; }
      notify(err?.message || 'Something went wrong.');
    };

    socket.on('connect', onConnect);
    socket.on('disconnect', onDisconnect);
    socket.on('connect_error', onConnectError);
    socket.on('room_joined', applyJoinedRoom);
    socket.on('user_joined', onUsers);
    socket.on('user_left', onUsers);
    socket.on('playback_updated', onPlayback);
    socket.on('video_changed', onVideoChanged);
    socket.on('playlist_updated', onPlaylist);
    socket.on('room_updated', onRoomUpdated);
    socket.on('room_closed', onRoomClosed);
    socket.on('new_chat_message', onChat);
    socket.on('new_reaction', onReaction);
    socket.on('error', onServerError);

    if (socket.connected) onConnect();
    else socket.connect();

    return () => {
      clearTimeout(joinTimer.current);
      if (socket.connected) socket.emit('leave_room', { room_id: roomId });
      socket.off('connect', onConnect);
      socket.off('disconnect', onDisconnect);
      socket.off('connect_error', onConnectError);
      socket.off('room_joined', applyJoinedRoom);
      socket.off('user_joined', onUsers);
      socket.off('user_left', onUsers);
      socket.off('playback_updated', onPlayback);
      socket.off('video_changed', onVideoChanged);
      socket.off('playlist_updated', onPlaylist);
      socket.off('room_updated', onRoomUpdated);
      socket.off('room_closed', onRoomClosed);
      socket.off('new_chat_message', onChat);
      socket.off('new_reaction', onReaction);
      socket.off('error', onServerError);
    };
    // Room fields are read through roomRef so room_updated (e.g. password change) doesn't re-join everyone.
  }, [hasRoom, fatal, currentUser?.uid, roomId, emitJoin, applyJoinedRoom, notify, refreshBackendToken]);

  // Disconnect when leaving the theater entirely.
  useEffect(() => () => { socket.disconnect(); }, []);

  // 3) Stream token for Drive videos (needed because <video> can't send headers).
  const loadStreamToken = useCallback(async () => {
    try {
      setStreamToken(await getStreamToken(roomId, backendToken));
    } catch (err) {
      if (err.code === 'not_in_room') emitJoin();
      else notify(err.message);
    }
  }, [roomId, backendToken, emitJoin, notify]);

  useEffect(() => {
    if (joined && driveVideoId && !streamToken) loadStreamToken();
  }, [joined, driveVideoId, streamToken, loadStreamToken]);

  const videoSrc = useMemo(() => {
    if (driveVideoId) return streamToken ? getRoomStreamUrl(roomId, streamToken, driveVideoId) : null;
    return directUrl || null;
  }, [driveVideoId, directUrl, streamToken, roomId]);

  // 4) Host controls → room.
  const emitPlayback = useCallback((playing, time) => {
    socket.emit('update_playback', {
      room_id: roomId,
      playback_state: { is_playing: playing, current_time: Math.max(0, Number(time) || 0) },
    }, (ack) => {
      if (ack?.error && ack.error !== 'rate_limited') notify(ack.error);
    });
  }, [roomId, notify]);

  const handleHostAction = useCallback((playing, time) => {
    setIsPlaying(playing);
    emitPlayback(playing, time);
  }, [emitPlayback]);

  const togglePlay = () => {
    if (!isHost || !joined || !videoSrc) return;
    handleHostAction(!isPlaying, playerRef.current?.currentTime() || 0);
  };

  // Heartbeat keeps late/drifting viewers aligned with the host.
  useEffect(() => {
    if (!isHost || !joined || !isPlaying || !videoSrc) return undefined;
    const id = setInterval(() => {
      // Report what the host's video is really doing; if it is paused (e.g.
      // autoplay blocked, buffering stall) don't tell viewers it's playing.
      if (playerRef.current?.isPaused()) return;
      emitPlayback(true, playerRef.current?.currentTime() || 0);
    }, HEARTBEAT_MS);
    return () => clearInterval(id);
  }, [isHost, joined, isPlaying, videoSrc, emitPlayback]);

  // Space toggles play/pause for the host.
  useEffect(() => {
    const onKey = (e) => {
      const tag = e.target?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'video' || e.target?.isContentEditable) return;
      if (e.code === 'Space' && isHost && joined) {
        e.preventDefault();
        togglePlay();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const handlePlayerFatal = useCallback((problem) => {
    if (problem.code === 'room_closed') setFatal({ title: 'Room closed', message: problem.message });
    else if (problem.code?.startsWith('stream_token')) setStreamToken(null); // fetch a fresh one
  }, []);

  // 5) Host video/playlist management.
  const handleMovieSelect = async (movie) => {
    const mode = browser;
    setBrowser(null);
    try {
      if (mode === 'addToPlaylist') {
        const playlist = await addPlaylistItem(roomId, { type: 'google_drive', video_id: movie.id, video_name: movie.name || '' }, backendToken);
        setRoom((prev) => ({ ...prev, playlist }));
        notify('Added to playlist.', 'success');
      } else {
        const updated = await setRoomVideo(roomId, { video_id: movie.id, video_name: movie.name || '' }, backendToken);
        setRoom((prev) => ({ ...prev, ...updated }));
        setIsPlaying(false);
        setSync(syncFrom({ current_time: 0 }));
      }
    } catch (err) {
      notify(err.message);
    }
  };

  const handlePlayItem = async (itemId) => {
    try {
      const updated = await playPlaylistItem(roomId, itemId, backendToken);
      setRoom((prev) => ({ ...prev, ...updated }));
      setIsPlaying(false);
      setSync(syncFrom({ current_time: 0 }));
    } catch (err) {
      notify(err.message);
    }
  };

  const handleRemoveItem = async (itemId) => {
    try {
      const playlist = await removePlaylistItem(roomId, itemId, backendToken);
      setRoom((prev) => ({ ...prev, playlist }));
    } catch (err) {
      notify(err.message);
    }
  };

  const shareRoom = async () => {
    const url = `${window.location.origin}/theater/${roomId}`;
    try {
      if (navigator.share) await navigator.share({ title: room?.name || 'CinemaSync room', text: 'Join my CinemaSync room', url });
      else {
        await navigator.clipboard.writeText(url);
        notify(`Link copied. Room code: ${roomId}`, 'success');
      }
    } catch (err) {
      if (err?.name !== 'AbortError') notify(`Copy this link to share: ${url}`, 'info');
    }
  };

  const submitPassword = () => {
    passwordRef.current = password.trim();
    if (!passwordRef.current) {
      setPasswordError('Please enter the room password.');
      return;
    }
    setPasswordError('');
    if (socket.connected) emitJoin();
    else socket.connect();
  };

  // ------------------------------------------------------------------ render

  if (fatal) {
    return (
      <Container maxWidth="sm" sx={{ mt: 8 }}>
        <Alert severity="error" variant="outlined" sx={{ mb: 3 }}>
          <Typography variant="h6" component="h1" gutterBottom>{fatal.title}</Typography>
          {fatal.message}
        </Alert>
        <Box sx={{ display: 'flex', gap: 2 }}>
          {fatal.retry && <Button variant="contained" onClick={() => window.location.reload()}>Try again</Button>}
          <Button variant="outlined" onClick={() => navigate('/my-rooms')}>Go to My Rooms</Button>
        </Box>
      </Container>
    );
  }

  if (status === 'loading' || !room) {
    return (
      <Box sx={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '80vh' }}>
        <CircularProgress aria-label="Loading room" />
      </Box>
    );
  }

  const statusLabel = reconnecting ? 'Reconnecting…' : joined ? 'Connected' : status === 'needs_password' ? 'Password required' : 'Joining…';

  return (
    <Container maxWidth="xl" sx={{ py: 2 }}>
      <Box sx={{ mb: 1, display: 'flex', alignItems: 'center', gap: 1 }} aria-live="polite">
        <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: joined && !reconnecting ? 'success.main' : 'warning.main' }} />
        <Typography variant="caption" color="text.secondary">
          {statusLabel}{isHost ? ' • You are the host' : ''} • Room code <strong>{roomId}</strong>
        </Typography>
      </Box>

      <Grid container spacing={2}>
        <Grid item xs={12} md={showChat && joined ? 8 : 12} lg={showChat && joined ? 9 : 12}>
          <Paper elevation={6} sx={{ overflow: 'hidden', borderRadius: 3, background: 'linear-gradient(135deg, #0F172A 0%, #1E293B 100%)' }}>
            <Box sx={{ p: 2, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1 }}>
              <Box sx={{ minWidth: 0 }}>
                <Typography variant="h5" component="h1" noWrap>{room.name}</Typography>
                {source.video_name && <Typography variant="body2" color="text.secondary" noWrap>{source.video_name}</Typography>}
              </Box>
              <Box sx={{ display: 'flex', gap: 1 }}>
                <Tooltip title="Viewers & playlist"><IconButton color="primary" onClick={() => setShowUsers(true)} aria-label="Viewers and playlist"><PeopleAlt /></IconButton></Tooltip>
                {joined && <Tooltip title={showChat ? 'Hide chat' : 'Show chat'}><IconButton color="primary" onClick={() => setShowChat((v) => !v)} aria-label="Toggle chat"><ChatIcon /></IconButton></Tooltip>}
                <Tooltip title="Share room link"><IconButton color="primary" onClick={shareRoom} aria-label="Share room link"><ShareIcon /></IconButton></Tooltip>
              </Box>
            </Box>

            <Box sx={{ position: 'relative', width: '100%', aspectRatio: '16 / 9', maxHeight: '72vh', bgcolor: '#000' }}>
              {videoSrc ? (
                <VideoPlayer
                  ref={playerRef}
                  src={videoSrc}
                  isHost={isHost}
                  isPlaying={isPlaying}
                  isMuted={isMuted}
                  sync={sync}
                  onHostAction={handleHostAction}
                  onFatalError={handlePlayerFatal}
                />
              ) : (
                <Box sx={{ height: '100%', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 2, textAlign: 'center', p: 2 }}>
                  {driveVideoId ? (
                    <><CircularProgress /><Typography color="text.secondary">Preparing video…</Typography></>
                  ) : (
                    <>
                      <Movie sx={{ fontSize: 72, opacity: 0.3 }} />
                      <Typography variant="h6" color="text.secondary">
                        {isHost ? 'Choose a movie to start the show' : 'Waiting for the host to pick a movie…'}
                      </Typography>
                      {isHost && <Button variant="contained" onClick={() => setBrowser('change')} disabled={!joined}>Browse my Google Drive</Button>}
                    </>
                  )}
                </Box>
              )}

              <AnimatePresence>
                {reaction && (
                  <motion.div key={reaction.key} initial={{ opacity: 0, scale: 0, y: 20 }} animate={{ opacity: 1, scale: 1, y: 0 }} exit={{ opacity: 0, scale: 0 }}
                    style={{ position: 'absolute', top: '40%', left: '50%', transform: 'translate(-50%, -50%)', fontSize: '4rem', zIndex: 10, pointerEvents: 'none' }}>
                    {reaction.emoji}
                  </motion.div>
                )}
              </AnimatePresence>
            </Box>

            <Box sx={{ p: 1.5, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 1, bgcolor: 'rgba(0,0,0,0.45)' }}>
              <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                <Tooltip title={isHost ? (isPlaying ? 'Pause for everyone' : 'Play for everyone') : 'Only the host controls playback'}>
                  <span>
                    <IconButton onClick={togglePlay} color="primary" disabled={!isHost || !joined || !videoSrc} aria-label={isPlaying ? 'Pause' : 'Play'}>
                      {isPlaying ? <Pause /> : <PlayArrow />}
                    </IconButton>
                  </span>
                </Tooltip>
                <Tooltip title={isMuted ? 'Unmute' : 'Mute'}>
                  <span><IconButton onClick={() => setIsMuted((m) => !m)} color="primary" disabled={!videoSrc} aria-label={isMuted ? 'Unmute' : 'Mute'}>{isMuted ? <VolumeOff /> : <VolumeUp />}</IconButton></span>
                </Tooltip>
                <Tooltip title="Fullscreen">
                  <span><IconButton onClick={() => playerRef.current?.toggleFullscreen()} color="primary" disabled={!videoSrc} aria-label="Fullscreen"><Fullscreen /></IconButton></span>
                </Tooltip>
                {isHost && (
                  <Button variant="outlined" size="small" startIcon={<Movie />} onClick={() => setBrowser('change')} disabled={!joined} sx={{ ml: 1 }}>
                    {videoSrc ? 'Change movie' : 'Select movie'}
                  </Button>
                )}
              </Box>
              {room.enable_reactions !== false && (
                <Box sx={{ display: 'flex', gap: 0.5 }}>
                  {REACTIONS.map((emoji) => (
                    <IconButton key={emoji} size="small" disabled={!joined} aria-label={`React ${emoji}`}
                      onClick={() => socket.emit('reaction', { room_id: roomId, reaction: emoji })}>
                      <span style={{ fontSize: '1.25rem', lineHeight: 1 }}>{emoji}</span>
                    </IconButton>
                  ))}
                </Box>
              )}
            </Box>
          </Paper>
        </Grid>

        {showChat && joined && (
          <Grid item xs={12} md={4} lg={3}>
            <Paper elevation={6} sx={{ height: { xs: 420, md: '100%' }, minHeight: 420, borderRadius: 3, overflow: 'hidden', background: 'rgba(30, 41, 59, 0.85)' }}>
              {room.enable_chat === false ? (
                <Box sx={{ p: 3 }}><Typography color="text.secondary">Chat is turned off in this room.</Typography></Box>
              ) : (
                <ChatPanel users={users} roomId={roomId} messages={messages} />
              )}
            </Paper>
          </Grid>
        )}
      </Grid>

      {isMobile && joined && !showChat && (
        <Fab color="primary" aria-label="Open chat" onClick={() => setShowChat(true)} sx={{ position: 'fixed', bottom: 16, right: 16 }}>
          <ChatIcon />
        </Fab>
      )}

      <Drawer anchor="right" open={showUsers} onClose={() => setShowUsers(false)}
        PaperProps={{ sx: { width: 320, maxWidth: '100vw', p: 2, background: 'linear-gradient(135deg, #0F172A 0%, #1E293B 100%)' } }}>
        <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', mb: 2 }}>
          <Typography variant="h6">Watching now ({users.length})</Typography>
          <IconButton onClick={() => setShowUsers(false)} aria-label="Close"><Close /></IconButton>
        </Box>
        <UserList users={users} currentUserId={currentUser?.uid} />
        <Typography variant="h6" sx={{ mt: 4, mb: 2 }}>Playlist</Typography>
        <PlaylistPanel playlist={room.playlist || []} isHost={isHost}
          onAdd={() => setBrowser('addToPlaylist')} onPlay={handlePlayItem} onRemove={handleRemoveItem} />
      </Drawer>

      <Dialog open={Boolean(browser)} onClose={() => setBrowser(null)} fullWidth maxWidth="md">
        <DialogTitle sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          {browser === 'addToPlaylist' ? 'Add a video to the playlist' : 'Choose a movie from your Google Drive'}
          <IconButton onClick={() => setBrowser(null)} aria-label="Close"><Close /></IconButton>
        </DialogTitle>
        <DialogContent dividers>
          {browser && <MovieBrowser onSelectMovie={handleMovieSelect} mode={browser} returnTo={`/theater/${roomId}`} />}
        </DialogContent>
      </Dialog>

      <Dialog open={status === 'needs_password'} onClose={() => navigate('/')} aria-labelledby="pw-title">
        <DialogTitle id="pw-title">This room is password protected</DialogTitle>
        <DialogContent>
          {passwordError && <Alert severity="error" sx={{ mb: 2 }}>{passwordError}</Alert>}
          <TextField autoFocus margin="dense" label="Room password" type="password" fullWidth value={password}
            onChange={(e) => setPassword(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); submitPassword(); } }} />
        </DialogContent>
        <DialogActions>
          <Button onClick={() => navigate('/')}>Cancel</Button>
          <Button variant="contained" onClick={submitPassword}>Join</Button>
        </DialogActions>
      </Dialog>

      <Snackbar key={toast?.key} open={Boolean(toast)} autoHideDuration={5000} onClose={() => setToast(null)}
        anchorOrigin={{ vertical: 'bottom', horizontal: 'center' }}>
        {toast ? <Alert severity={toast.severity} onClose={() => setToast(null)} variant="filled">{toast.message}</Alert> : undefined}
      </Snackbar>
    </Container>
  );
};

// Remount per room so password, chat and player state never leak between rooms.
const TheaterRoute = () => {
  const { roomId } = useParams();
  return <Theater key={(roomId || '').toUpperCase()} />;
};

export default TheaterRoute;
