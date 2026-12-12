import { useEffect, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  Box,
  Container,
  Typography,
  TextField,
  Button,
  Paper,
  Grid,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Switch,
  FormControlLabel,
  Divider,
  useTheme,
  Chip,
  Alert,
  Dialog,
  DialogTitle,
  DialogContent,
  IconButton,
} from '@mui/material';
import { Add, AddToDrive, Movie, Link as LinkIcon, Public, Lock, Close } from '@mui/icons-material';
import { motion } from 'framer-motion';
import { useAuth } from '../context/AuthContext';
import { createRoom as apiCreateRoom, driveConnectErrorMessage } from '../utils/api';
import MovieBrowser from '../components/movies/MovieBrowser';

const DRAFT_KEY = 'cinemasync-create-room-draft';
const EMPTY_FORM = {
  name: '',
  description: '',
  privacy: 'private',
  allowChat: true,
  allowReactions: true,
  password: '',
  movieSource: 'googleDrive',
  movieLink: '',
};

const isHttpUrl = (value) => {
  try {
    const url = new URL(value);
    return url.protocol === 'http:' || url.protocol === 'https:';
  } catch {
    return false;
  }
};

const CreateRoom = () => {
  const theme = useTheme();
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const { backendToken } = useAuth();
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [loading, setLoading] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  // Restore a draft saved before the Google Drive redirect (password is never saved).
  const [roomData, setRoomData] = useState(() => {
    try {
      const draft = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null');
      return draft ? { ...EMPTY_FORM, ...draft.form, password: '' } : EMPTY_FORM;
    } catch {
      return EMPTY_FORM;
    }
  });
  const [selectedDriveVideo, setSelectedDriveVideo] = useState(() => {
    try {
      return JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null')?.video || null;
    } catch {
      return null;
    }
  });

  // Result of the Google OAuth redirect: /create-room?drive=connected|error
  useEffect(() => {
    const drive = searchParams.get('drive');
    if (!drive) return;
    if (drive === 'connected') {
      setNotice('Google Drive connected. Now choose a video.');
      setPickerOpen(true);
    } else {
      setError(driveConnectErrorMessage(searchParams.get('drive_error')));
    }
    setSearchParams({}, { replace: true });
  }, [searchParams, setSearchParams]);

  // Keep a draft so the form survives the Google redirect.
  useEffect(() => {
    const { password: _omit, ...form } = roomData;
    sessionStorage.setItem(DRAFT_KEY, JSON.stringify({ form, video: selectedDriveVideo }));
  }, [roomData, selectedDriveVideo]);

  const handleChange = (e) => {
    const { name, value } = e.target;
    setRoomData((prev) => ({ ...prev, [name]: value }));
  };

  const handleSwitchChange = (e) => {
    const { name, checked } = e.target;
    setRoomData((prev) => ({ ...prev, [name]: checked }));
  };

  const buildMovieSource = () => {
    if (roomData.movieSource === 'directLink') {
      return { type: 'direct_link', value: roomData.movieLink.trim() };
    }
    if (roomData.movieSource === 'googleDrive' && selectedDriveVideo) {
      return { type: 'google_drive', video_id: selectedDriveVideo.id, video_name: selectedDriveVideo.name };
    }
    return { type: 'none' };
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    if (!backendToken) {
      setError('Your session has expired. Please sign in again.');
      return;
    }
    if (!roomData.name.trim()) {
      setError('Please give your room a name.');
      return;
    }
    if (roomData.movieSource === 'directLink' && !isHttpUrl(roomData.movieLink.trim())) {
      setError('Please enter a valid video link starting with http:// or https://');
      return;
    }

    setLoading(true);
    try {
      const newRoom = await apiCreateRoom({
        name: roomData.name.trim(),
        description: roomData.description.trim(),
        is_private: roomData.privacy === 'private',
        password: roomData.privacy === 'private' && roomData.password ? roomData.password : null,
        enable_chat: roomData.allowChat,
        enable_reactions: roomData.allowReactions,
        movie_source: buildMovieSource(),
      }, backendToken);
      if (roomData.password) {
        sessionStorage.setItem(`cinemasync-room-pw-${newRoom.room_id}`, roomData.password);
      }
      sessionStorage.removeItem(DRAFT_KEY);
      navigate(`/theater/${newRoom.room_id}`);
    } catch (err) {
      setError(err.message || 'Could not create the room. Please try again.');
    } finally {
      setLoading(false);
    }
  };

  return (
    <>
    <Container maxWidth="md">
      <motion.div
        initial={{ opacity: 0, y: 20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.5 }}
      >
        <Box sx={{ mt: 4, mb: 6 }}>
          <Typography 
            variant="h3" 
            component="h1" 
            gutterBottom 
            align="center"
            sx={{
              fontWeight: 700,
              background: `linear-gradient(90deg, ${theme.palette.primary.main}, ${theme.palette.secondary.main})`,
              WebkitBackgroundClip: 'text',
              WebkitTextFillColor: 'transparent',
              mb: 4,
            }}
          >
            Create a Movie Room
          </Typography>
          
          <Paper
            elevation={6}
            component="form"
            onSubmit={handleSubmit}
            sx={{
              p: 4,
              borderRadius: '16px',
              background: 'rgba(30, 41, 59, 0.8)',
              backdropFilter: 'blur(10px)',
              border: '1px solid rgba(255, 255, 255, 0.1)',
            }}
          >
            {notice && !error && (
              <Alert severity="success" sx={{ width: '100%', mb: 2 }} onClose={() => setNotice('')}>
                {notice}
              </Alert>
            )}
            {error && (
              <Alert severity="error" sx={{ width: '100%', mb: 2 }} role="alert">
                {error}
              </Alert>
            )}
            <Grid container spacing={3}>
              {/* Room Details Section */}
              <Grid item xs={12}>
                <Typography variant="h5" component="h2" gutterBottom>
                  Room Details
                </Typography>
                <Divider sx={{ mb: 3 }} />
              </Grid>
              
              <Grid item xs={12} md={6}>
                <TextField
                  required
                  fullWidth
                  label="Room Name"
                  name="name"
                  value={roomData.name}
                  onChange={handleChange}
                  variant="outlined"
                  placeholder="Movie Night with Friends"
                  InputProps={{
                    sx: {
                      borderRadius: '8px',
                    },
                  }}
                />
              </Grid>
              
              <Grid item xs={12} md={6}>
                <FormControl fullWidth>
                  <InputLabel id="privacy-label">Privacy Setting</InputLabel>
                  <Select
                    labelId="privacy-label"
                    id="privacy"
                    name="privacy"
                    value={roomData.privacy}
                    label="Privacy Setting"
                    onChange={handleChange}
                    sx={{ borderRadius: '8px' }}
                  >
                    <MenuItem value="public">
                      <Box sx={{ display: 'flex', alignItems: 'center' }}>
                        <Public sx={{ mr: 1, color: theme.palette.success.main }} />
                        Public (Anyone with the link)
                      </Box>
                    </MenuItem>
                    <MenuItem value="private">
                      <Box sx={{ display: 'flex', alignItems: 'center' }}>
                        <Lock sx={{ mr: 1, color: theme.palette.primary.main }} />
                        Private (Invite only)
                      </Box>
                    </MenuItem>
                  </Select>
                </FormControl>
              </Grid>
              
              <Grid item xs={12}>
                <TextField
                  fullWidth
                  label="Room Description"
                  name="description"
                  value={roomData.description}
                  onChange={handleChange}
                  variant="outlined"
                  multiline
                  rows={3}
                  placeholder="Tell your friends what you're watching"
                  InputProps={{
                    sx: {
                      borderRadius: '8px',
                    },
                  }}
                />
              </Grid>
              
              {roomData.privacy === 'private' && (
                <Grid item xs={12} md={6}>
                  <TextField
                    fullWidth
                    label="Room Password (Optional)"
                    name="password"
                    type="password"
                    value={roomData.password}
                    onChange={handleChange}
                    variant="outlined"
                    placeholder="Leave empty for no password"
                    InputProps={{
                      sx: {
                        borderRadius: '8px',
                      },
                    }}
                  />
                </Grid>
              )}
              
              <Grid item xs={12} md={roomData.privacy === 'private' ? 6 : 12}>
                <Box sx={{ display: 'flex', gap: 3 }}>
                  <FormControlLabel
                    control={
                      <Switch
                        checked={roomData.allowChat}
                        onChange={handleSwitchChange}
                        name="allowChat"
                        color="primary"
                      />
                    }
                    label="Enable Chat"
                  />
                  <FormControlLabel
                    control={
                      <Switch
                        checked={roomData.allowReactions}
                        onChange={handleSwitchChange}
                        name="allowReactions"
                        color="primary"
                      />
                    }
                    label="Enable Reactions"
                  />
                </Box>
              </Grid>
              
              {/* Movie Source Section */}
              <Grid item xs={12} sx={{ mt: 2 }}>
                <Typography variant="h5" component="h2" gutterBottom>
                  Movie Source
                </Typography>
                <Divider sx={{ mb: 3 }} />
              </Grid>
              
              <Grid item xs={12}>
                <FormControl fullWidth>
                  <InputLabel id="movie-source-label">Movie Source</InputLabel>
                  <Select
                    labelId="movie-source-label"
                    id="movieSource"
                    name="movieSource"
                    value={roomData.movieSource}
                    label="Movie Source"
                    onChange={handleChange}
                    sx={{ borderRadius: '8px' }}
                  >
                    <MenuItem value="googleDrive">
                      <Box sx={{ display: 'flex', alignItems: 'center' }}>
                        <AddToDrive sx={{ mr: 1 }} />
                        Google Drive
                      </Box>
                    </MenuItem>
                    <MenuItem value="directLink">
                      <Box sx={{ display: 'flex', alignItems: 'center' }}>
                        <LinkIcon sx={{ mr: 1 }} />
                        Direct Video Link
                      </Box>
                    </MenuItem>
                    <MenuItem value="uploadLater">
                      <Box sx={{ display: 'flex', alignItems: 'center' }}>
                        <Movie sx={{ mr: 1 }} />
                        Add Movie Later
                      </Box>
                    </MenuItem>
                  </Select>
                </FormControl>
              </Grid>

              {roomData.movieSource === 'directLink' && (
                <Grid item xs={12}>
                  <TextField
                    fullWidth
                    label={'Direct Video URL'}
                    name="movieLink"
                    value={roomData.movieLink}
                    onChange={handleChange}
                    variant="outlined"
                    placeholder={'https://example.com/video.mp4'}
                    helperText="A public link to an MP4/WebM file. Viewers' browsers load it directly."
                    required
                    InputProps={{
                      sx: {
                        borderRadius: '8px',
                      },
                      startAdornment: (
                        <LinkIcon sx={{ color: 'text.secondary', mr: 1 }} />
                      ),
                    }}
                  />
                </Grid>
              )}

              {roomData.movieSource === 'googleDrive' && (
                <Grid item xs={12}>
                  <Box sx={{ display: 'flex', gap: 2, alignItems: 'center', flexWrap: 'wrap' }}>
                    <Button variant="contained" onClick={() => setPickerOpen(true)}>
                      {selectedDriveVideo ? 'Choose a different video' : 'Choose video from Google Drive'}
                    </Button>
                    {selectedDriveVideo ? (
                      <Chip label={selectedDriveVideo.name} onDelete={() => setSelectedDriveVideo(null)} color="primary" />
                    ) : (
                      <Typography variant="body2" color="text.secondary">
                        Optional — you can also pick the movie inside the room.
                      </Typography>
                    )}
                  </Box>
                </Grid>
              )}

              {/* Create Room Button */}
              <Grid item xs={12} sx={{ mt: 2 }}>
                <motion.div
                  whileHover={{ scale: 1.02 }}
                  whileTap={{ scale: 0.98 }}
                >
                  <Button
                    type="submit"
                    fullWidth
                    variant="contained"
                    size="large"
                    disabled={loading}
                    startIcon={<Add />}
                    sx={{ 
                      py: 1.5,
                      borderRadius: '8px',
                      background: `linear-gradient(90deg, ${theme.palette.primary.main}, ${theme.palette.secondary.main})`,
                      '&:hover': {
                        background: `linear-gradient(90deg, ${theme.palette.primary.dark}, ${theme.palette.secondary.dark})`,
                      }
                    }}
                  >
                    {loading ? 'Creating...' : 'Create Room'}
                  </Button>
                </motion.div>
              </Grid>
            </Grid>
          </Paper>
          
          <Box sx={{ mt: 4, textAlign: 'center' }}>
            <Typography variant="body2" color="text.secondary">
              By creating a room, you agree to our Terms of Service and Community Guidelines
            </Typography>
          </Box>
        </Box>
      </motion.div>
    </Container>
    <Dialog open={pickerOpen} onClose={() => setPickerOpen(false)} fullWidth maxWidth="md">
      <DialogTitle sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        Choose a video from your Google Drive
        <IconButton onClick={() => setPickerOpen(false)} aria-label="Close"><Close /></IconButton>
      </DialogTitle>
      <DialogContent dividers>
        {pickerOpen && (
          <MovieBrowser
            returnTo="/create-room"
            onSelectMovie={(v) => {
              setSelectedDriveVideo({ id: v.id, name: v.name });
              setPickerOpen(false);
            }}
          />
        )}
      </DialogContent>
    </Dialog>
    </>
  );
};

export default CreateRoom;
