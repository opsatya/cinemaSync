import { useRef, useEffect, useState, forwardRef, useImperativeHandle, useCallback } from 'react';
import { Box, Typography, CircularProgress, Button } from '@mui/material';
import { probeStreamError } from '../../utils/api';

// Viewers re-seek only when they drift further than this from the host.
// Smaller values cause visible stutter on every heartbeat.
const VIEWER_DRIFT_SECONDS = 2;

const MEDIA_ERROR_MESSAGES = {
  2: 'Network error while loading the video. Check your connection and retry.',
  3: 'The video could not be decoded. The file may be damaged.',
  4: "Your browser can't play this video format. MP4 (H.264 video + AAC audio) works in every browser.",
};

/**
 * Props
 *  src            stream URL (Drive proxy or direct link)
 *  isHost         host gets native controls; their play/pause/seek drive the room
 *  isPlaying      desired state from the room
 *  isMuted
 *  sync           { time, receivedAt } — room position at a moment (performance.now())
 *  onHostAction   (isPlaying, currentTime) => void  — host used the controls
 *  onTimeUpdate   (currentTime) => void
 *  onFatalError   ({ code, message }) => void — e.g. room closed, video changed
 */
const VideoPlayer = forwardRef(({ src, isHost = false, isPlaying, isMuted, sync, onHostAction, onTimeUpdate, onFatalError }, ref) => {
  const containerRef = useRef(null);
  const videoRef = useRef(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(Boolean(src));
  const [needsClick, setNeedsClick] = useState(false);
  // What *we* (not the user) just asked the element to do. The matching media
  // event is swallowed instead of being echoed back to the room as a host
  // action. Event-based, not timer-based: a seek over the Drive proxy can take
  // seconds to report 'seeked'.
  const expected = useRef({ playing: null, seekTo: null });

  useImperativeHandle(ref, () => ({
    async toggleFullscreen() {
      try {
        if (document.fullscreenElement) await document.exitFullscreen();
        else await containerRef.current?.requestFullscreen?.();
      } catch {
        /* fullscreen not allowed (e.g. iframe) — ignore */
      }
    },
    currentTime: () => videoRef.current?.currentTime || 0,
    isPaused: () => videoRef.current?.paused ?? true,
  }), []);

  useEffect(() => {
    setError(null);
    setNeedsClick(false);
    setLoading(Boolean(src));
    expected.current = { playing: null, seekTo: null };
  }, [src]);

  const tryPlay = useCallback(async (programmaticCall = false) => {
    const el = videoRef.current;
    if (!el) return;
    if (programmaticCall) expected.current.playing = true;
    try {
      await el.play();
      setNeedsClick(false);
    } catch (err) {
      // No 'play' event follows a rejected play(), so stop expecting one.
      if (programmaticCall) expected.current.playing = null;
      if (err?.name === 'NotAllowedError') {
        // Browsers block autoplay with sound until the user interacts.
        setNeedsClick(true);
      } else if (err?.name !== 'AbortError') {
        setError('Playback failed. Please press Retry.');
      }
    }
  }, []);

  // Apply desired play/pause.
  useEffect(() => {
    const el = videoRef.current;
    if (!el || error) return;
    if (isPlaying && el.paused) tryPlay(true);
    if (!isPlaying && !el.paused) {
      expected.current.playing = false;
      el.pause();
    }
  }, [isPlaying, src, error, tryPlay]);

  useEffect(() => {
    if (videoRef.current) videoRef.current.muted = isMuted;
  }, [isMuted, src]);

  // Follow the room position (viewers always; host only on initial join).
  useEffect(() => {
    const el = videoRef.current;
    if (!el || !sync || typeof sync.time !== 'number') return;
    const elapsed = isPlaying ? (performance.now() - sync.receivedAt) / 1000 : 0;
    const target = Math.max(0, sync.time + elapsed);
    const apply = () => {
      if (Math.abs((el.currentTime || 0) - target) > (isHost ? 0.5 : VIEWER_DRIFT_SECONDS)) {
        expected.current.seekTo = target;
        el.currentTime = target;
      }
    };
    if (el.readyState >= 1) apply();
    else el.addEventListener('loadedmetadata', apply, { once: true });
    return () => el.removeEventListener('loadedmetadata', apply);
    // isPlaying intentionally omitted: only a new sync point should seek.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sync, src, isHost]);

  const reportHostAction = (playing) => {
    if (!isHost || !videoRef.current) return;
    onHostAction?.(playing, videoRef.current.currentTime || 0);
  };

  const onPlayEvent = (playing) => {
    if (expected.current.playing === playing) {
      expected.current.playing = null;
      return;
    }
    reportHostAction(playing);
  };

  const onSeekedEvent = () => {
    const el = videoRef.current;
    const target = expected.current.seekTo;
    if (target !== null && el && Math.abs(el.currentTime - target) < 1) {
      expected.current.seekTo = null;
      return;
    }
    reportHostAction(!el?.paused);
  };

  const handleError = async () => {
    setLoading(false);
    const mediaCode = videoRef.current?.error?.code;
    const problem = src ? await probeStreamError(src) : null;
    if (problem) {
      if (['room_closed', 'video_changed', 'stream_token_expired', 'stream_token_invalid'].includes(problem.code)) {
        onFatalError?.(problem);
      }
      setError(problem.message);
    } else {
      setError(MEDIA_ERROR_MESSAGES[mediaCode] || 'This video could not be played.');
    }
  };

  const retry = () => {
    setError(null);
    setLoading(true);
    videoRef.current?.load();
  };

  const overlay = { position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 3 };

  return (
    <Box ref={containerRef} sx={{ width: '100%', height: '100%', position: 'relative', bgcolor: '#000', overflow: 'hidden', borderRadius: 1 }}>
      {src ? (
        <video
          key={src}
          ref={videoRef}
          src={src}
          style={{ width: '100%', height: '100%', objectFit: 'contain' }}
          controls={isHost}
          controlsList="nodownload noplaybackrate"
          disablePictureInPicture={!isHost}
          playsInline
          preload="metadata"
          onLoadedData={() => setLoading(false)}
          onCanPlay={() => setLoading(false)}
          onPlaying={() => { setLoading(false); setNeedsClick(false); }}
          onWaiting={() => setLoading(true)}
          onError={handleError}
          onPlay={() => onPlayEvent(true)}
          onPause={() => { if (!videoRef.current?.ended) onPlayEvent(false); }}
          onEnded={() => reportHostAction(false)}
          onSeeked={onSeekedEvent}
          onTimeUpdate={(e) => onTimeUpdate?.(e.currentTarget.currentTime || 0)}
        />
      ) : null}

      {loading && !error && src && (
        <Box sx={{ ...overlay, pointerEvents: 'none', bgcolor: 'rgba(0,0,0,0.35)' }}>
          <CircularProgress color="secondary" aria-label="Loading video" />
        </Box>
      )}

      {needsClick && !error && (
        <Box sx={{ ...overlay, bgcolor: 'rgba(0,0,0,0.55)' }}>
          <Button variant="contained" size="large" onClick={() => { setNeedsClick(false); tryPlay(); }}>
            Click to start watching
          </Button>
        </Box>
      )}

      {error && (
        <Box sx={{ ...overlay, flexDirection: 'column', gap: 2, p: 3, textAlign: 'center', bgcolor: 'rgba(0,0,0,0.8)' }} role="alert">
          <Typography variant="h6" color="error.light">{error}</Typography>
          <Button variant="contained" onClick={retry}>Retry</Button>
        </Box>
      )}
    </Box>
  );
});

VideoPlayer.displayName = 'VideoPlayer';
export default VideoPlayer;
