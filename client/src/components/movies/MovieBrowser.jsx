import { useState, useEffect, useCallback, useMemo } from 'react';
import {
  Box, Typography, TextField, InputAdornment, Button, CircularProgress, Alert,
  List, ListItem, ListItemButton, ListItemAvatar, ListItemText, Avatar,
} from '@mui/material';
import { Search, Movie, Refresh } from '@mui/icons-material';
import { fetchDriveVideos, getGoogleAuthUrl, getGoogleHealth, getGoogleTokensStatus } from '../../utils/api';
import { useAuth } from '../../context/AuthContext';

const formatSize = (bytes) => {
  const n = Number(bytes);
  if (!n) return '';
  if (n >= 1e9) return `${(n / 1e9).toFixed(1)} GB`;
  return `${Math.max(1, Math.round(n / 1e6))} MB`;
};

const isBrowserFriendly = (mime) => !mime || /mp4|webm|ogg|quicktime/.test(mime);

/**
 * Lists the signed-in user's Google Drive videos.
 * States: checking → not configured | not connected | loading → list | error.
 */
const MovieBrowser = ({ onSelectMovie, mode = 'change', returnTo }) => {
  const { backendToken } = useAuth();
  const [state, setState] = useState('checking');
  const [error, setError] = useState('');
  const [videos, setVideos] = useState([]);
  const [query, setQuery] = useState('');
  const [connecting, setConnecting] = useState(false);

  const load = useCallback(async () => {
    setError('');
    setState('checking');
    try {
      const health = await getGoogleHealth();
      if (!health.env_ok) {
        setState('not_configured');
        return;
      }
      if (!(await getGoogleTokensStatus(backendToken))) {
        setState('not_connected');
        return;
      }
      setState('loading');
      setVideos(await fetchDriveVideos(backendToken));
      setState('ready');
    } catch (err) {
      if (err.code === 'drive_not_connected' || err.code === 'drive_reauth_required') {
        setError(err.code === 'drive_reauth_required' ? err.message : '');
        setState('not_connected');
      } else {
        setError(err.message);
        setState('error');
      }
    }
  }, [backendToken]);

  useEffect(() => { load(); }, [load]);

  const connectDrive = async () => {
    setConnecting(true);
    try {
      // Full-page redirect: Google sends the browser back to `returnTo` with ?drive=connected|error.
      window.location.href = await getGoogleAuthUrl(backendToken, returnTo || window.location.pathname);
    } catch (err) {
      setError(err.message);
      setConnecting(false);
    }
  };

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return q ? videos.filter((v) => (v.name || '').toLowerCase().includes(q)) : videos;
  }, [videos, query]);

  if (state === 'checking' || state === 'loading') {
    return (
      <Box sx={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 2, py: 6 }}>
        <CircularProgress />
        <Typography color="text.secondary">{state === 'checking' ? 'Checking your Google Drive connection…' : 'Loading your videos…'}</Typography>
      </Box>
    );
  }

  if (state === 'not_configured') {
    return <Alert severity="warning">Google Drive is not configured on the server yet. You can still create a room with a direct video link.</Alert>;
  }

  if (state === 'not_connected') {
    return (
      <Box sx={{ textAlign: 'center', py: 4 }}>
        {error && <Alert severity="warning" sx={{ mb: 2, textAlign: 'left' }}>{error}</Alert>}
        <Typography sx={{ mb: 2 }}>Connect your Google Drive to pick a video. Viewers don&apos;t need to connect anything.</Typography>
        <Button variant="contained" onClick={connectDrive} disabled={connecting}>
          {connecting ? 'Opening Google…' : 'Connect Google Drive'}
        </Button>
      </Box>
    );
  }

  if (state === 'error') {
    return (
      <Alert severity="error" action={<Button color="inherit" size="small" onClick={load} startIcon={<Refresh />}>Retry</Button>}>
        {error}
      </Alert>
    );
  }

  return (
    <Box>
      <Box sx={{ display: 'flex', gap: 1, mb: 2 }}>
        <TextField fullWidth size="small" placeholder="Search your videos" value={query} onChange={(e) => setQuery(e.target.value)}
          InputProps={{ startAdornment: <InputAdornment position="start"><Search /></InputAdornment> }}
          inputProps={{ 'aria-label': 'Search your videos' }} />
        <Button onClick={load} startIcon={<Refresh />}>Refresh</Button>
      </Box>

      {videos.length === 0 ? (
        <Alert severity="info">No videos found in your Google Drive. Upload an MP4 to Drive and press Refresh.</Alert>
      ) : filtered.length === 0 ? (
        <Typography color="text.secondary" sx={{ py: 2 }}>No videos match “{query}”.</Typography>
      ) : (
        <List dense sx={{ maxHeight: 420, overflowY: 'auto' }}>
          {filtered.map((v) => (
            <ListItem key={v.id} disablePadding>
              <ListItemButton onClick={() => onSelectMovie(v)}
                aria-label={mode === 'addToPlaylist' ? `Add ${v.name} to playlist` : `Play ${v.name}`}>
                <ListItemAvatar>
                  {v.thumbnailLink
                    ? <Avatar variant="rounded" src={v.thumbnailLink} alt="" imgProps={{ referrerPolicy: 'no-referrer' }} />
                    : <Avatar variant="rounded"><Movie /></Avatar>}
                </ListItemAvatar>
                <ListItemText
                  primary={v.name}
                  secondary={[formatSize(v.size), isBrowserFriendly(v.mimeType) ? null : 'May not play in all browsers (MP4 recommended)']
                    .filter(Boolean).join(' • ')}
                />
                <Typography variant="button" color="primary" sx={{ ml: 2, whiteSpace: 'nowrap' }}>
                  {mode === 'addToPlaylist' ? 'Add' : 'Play'}
                </Typography>
              </ListItemButton>
            </ListItem>
          ))}
        </List>
      )}
    </Box>
  );
};

export default MovieBrowser;
