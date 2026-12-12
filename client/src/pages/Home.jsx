import { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Box,
  Button,
  Typography,
  Card,
  CardContent,
  TextField,
  useTheme,
} from '@mui/material';
import Grid from '@mui/material/Unstable_Grid2';
import { Add, Group, Movie, PlayArrow } from '@mui/icons-material';
import { motion } from 'framer-motion';

const Home = () => {
  const theme = useTheme();
  const navigate = useNavigate();
  const [roomCode, setRoomCode] = useState('');

  const handleJoinRoom = () => {
    const normalizedCode = roomCode.trim().toUpperCase();
    if (normalizedCode) {
      navigate(`/theater/${normalizedCode}`);
    }
  };

  const handleCreateRoom = () => {
    // In a real app, this would create a room and then navigate
    navigate('/create-room');
  };

  const containerVariants = {
    hidden: { opacity: 0 },
    visible: {
      opacity: 1,
      transition: {
        staggerChildren: 0.2,
      },
    },
  };

  const itemVariants = {
    hidden: { y: 20, opacity: 0 },
    visible: {
      y: 0,
      opacity: 1,
    },
  };

  const features = [
    {
      icon: <Group fontSize="large" />,
      title: 'Watch Together',
      description: 'Enjoy movies in perfect sync with friends, no matter where they are.',
    },
    {
      icon: <Movie fontSize="large" />,
      title: 'Share Movies',
      description: 'Easily share movies from Google Drive with your watching party.',
    },
    {
      icon: <PlayArrow fontSize="large" />,
      title: 'Real-time Sync',
      description: 'Playback controls are synchronized across all viewers in real-time.',
    },
  ];

  return (
    <Box sx={{ width: '100%', overflow: 'hidden' }}>
      {/* Hero Section */}
      <Box
        sx={{
          height: { xs: 'auto', md: '70vh' },
          display: 'flex',
          flexDirection: { xs: 'column', md: 'row' },
          alignItems: 'center',
          justifyContent: 'space-between',
          mb: 8,
          mt: { xs: 0, md: -4 },
        }}
      >
        <Box sx={{ width: { xs: '100%', md: '50%' }, mb: { xs: 4, md: 0 } }}>
          <motion.div
            initial={{ opacity: 0, x: -50 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ duration: 0.8 }}
          >
            <Typography
              variant="h2"
              component="h1"
              gutterBottom
              sx={{
                fontWeight: 800,
                background: `linear-gradient(90deg, ${theme.palette.primary.main}, ${theme.palette.secondary.main})`,
                WebkitBackgroundClip: 'text',
                WebkitTextFillColor: 'transparent',
              }}
            >
              Watch Movies Together, Anywhere
            </Typography>
          </motion.div>

          <motion.div
            initial={{ opacity: 0, x: -50 }}
            animate={{ opacity: 1, x: 0 }}
            transition={{ duration: 0.8, delay: 0.2 }}
          >
            <Typography variant="h6" color="textSecondary" paragraph sx={{ mb: 4 }}>
              CinemaSync brings the movie theater experience to you and your friends,
              synchronizing playback so everyone watches together in perfect harmony.
            </Typography>
          </motion.div>

          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.4 }}
          >
            <Box sx={{ display: 'flex', flexDirection: { xs: 'column', sm: 'row' }, gap: 2 }}>
              <TextField
                fullWidth
                variant="outlined"
                placeholder="Enter room code"
                value={roomCode}
                onChange={(e) => setRoomCode(e.target.value)}
                InputProps={{
                  sx: {
                    borderRadius: '50px',
                    backgroundColor: 'rgba(255, 255, 255, 0.05)',
                  },
                }}
              />
              <Button
                variant="contained"
                color="primary"
                size="large"
                onClick={handleJoinRoom}
                sx={{
                  borderRadius: '50px',
                  px: 4,
                  whiteSpace: 'nowrap',
                }}
              >
                Join Room
              </Button>
            </Box>
          </motion.div>

          <motion.div
            initial={{ opacity: 0, y: 20 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, delay: 0.6 }}
          >
            <Button
              variant="outlined"
              color="secondary"
              size="large"
              startIcon={<Add />}
              onClick={handleCreateRoom}
              sx={{ mt: 2, borderRadius: '50px', px: 4 }}
            >
              Create New Room
            </Button>
          </motion.div>
        </Box>

        <Box
          sx={{
            width: { xs: '100%', md: '47%' },
            minWidth: 0,
          }}
        >
          <motion.div
            initial={{ opacity: 0, scale: 0.8 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.8, delay: 0.3 }}
            style={{ width: '100%' }}
          >
            <Box
              sx={{
                p: { xs: 1.25, sm: 2 },
                borderRadius: '24px',
                background: 'linear-gradient(145deg, #222840 0%, #111522 100%)',
                border: '1px solid rgba(255,255,255,0.09)',
                boxShadow: '0 28px 90px rgba(0,0,0,0.42), inset 0 1px rgba(255,255,255,0.08)',
              }}
            >
              <Box sx={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', px: 1, pb: 1.5 }}>
                <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
                  <Movie sx={{ color: '#c6a0ff', fontSize: 19 }} />
                  <Typography variant="caption" sx={{ color: 'rgba(255,255,255,0.78)', fontWeight: 700, letterSpacing: 1.1 }}>
                    YOUR MOVIE NIGHT
                  </Typography>
                </Box>
                <Typography variant="caption" sx={{ color: 'rgba(255,255,255,0.48)' }}>CINEMASYNC</Typography>
              </Box>

              <Box sx={{
                position: 'relative', aspectRatio: '16 / 9', overflow: 'hidden', borderRadius: 2,
                display: 'flex', alignItems: 'center', justifyContent: 'center', textAlign: 'center',
                px: 2, bgcolor: '#12182a',
                background: 'radial-gradient(ellipse at 50% 45%, rgba(116,65,199,0.26), transparent 48%), linear-gradient(145deg, #1b2440 0%, #111522 72%)',
                '&::before': { content: '""', position: 'absolute', width: 230, height: 230, borderRadius: '50%', border: '1px solid rgba(191,157,255,0.09)' },
                '&::after': { content: '""', position: 'absolute', width: 310, height: 310, borderRadius: '50%', border: '1px solid rgba(191,157,255,0.06)' },
              }}>
                <Box sx={{ position: 'relative', zIndex: 1, maxWidth: 420, display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
                  <Box sx={{
                    width: 58, height: 58, mb: 1.5, borderRadius: '18px', display: 'grid', placeItems: 'center',
                    color: '#d4b7ff', bgcolor: 'rgba(145,94,225,0.16)', border: '1px solid rgba(194,158,255,0.22)',
                    boxShadow: '0 0 42px rgba(135,83,217,0.18)',
                  }}>
                    {roomCode.trim() ? <Group sx={{ fontSize: 30 }} /> : <Movie sx={{ fontSize: 30 }} />}
                  </Box>
                  <Typography variant="h5" sx={{ color: 'white', fontWeight: 750, mb: 0.75 }}>
                    {roomCode.trim() ? 'You’re almost in' : 'Your movie night starts here'}
                  </Typography>
                  <Typography variant="body2" sx={{ color: 'rgba(226,231,245,0.68)', mb: 2, maxWidth: 350 }}>
                    {roomCode.trim()
                      ? 'Join your friends and watch together in sync.'
                      : 'Enter a room code to join friends and watch together in sync.'}
                  </Typography>
                  {roomCode.trim() ? (
                    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap', justifyContent: 'center' }}>
                      <Typography sx={{ px: 1.5, py: 0.6, borderRadius: 1.5, color: '#e6d4ff', bgcolor: 'rgba(145,94,225,0.14)', border: '1px solid rgba(194,158,255,0.2)', fontFamily: 'monospace', letterSpacing: 2, fontWeight: 700 }}>
                        {roomCode.trim().toUpperCase()}
                      </Typography>
                    </Box>
                  ) : (
                    <Typography variant="caption" sx={{ color: 'rgba(226,231,245,0.48)', letterSpacing: 0.3 }}>
                      Your friends’ room is just one code away
                    </Typography>
                  )}
                </Box>
              </Box>
            </Box>
          </motion.div>
        </Box>
      </Box>

      {/* Features Section */}
      <Typography
        variant="h3"
        component="h2"
        align="center"
        gutterBottom
        sx={{ mb: 6 }}
      >
        <motion.span
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.5 }}
        >
          The Ultimate Movie Night
        </motion.span>
      </Typography>

      <motion.div
        variants={containerVariants}
        initial="hidden"
        animate="visible"
      >
        <Grid container spacing={4}>
          {features.map((feature, index) => (
            <Grid xs={12} md={4} key={index}>
              <motion.div variants={itemVariants}>
                <Card
                  sx={{
                    height: '100%',
                    display: 'flex',
                    flexDirection: 'column',
                    backgroundColor: 'rgba(30, 41, 59, 0.7)',
                    backdropFilter: 'blur(10px)',
                    transition: 'transform 0.3s ease-in-out',
                    '&:hover': {
                      transform: 'translateY(-10px)',
                    },
                  }}
                >
                  <CardContent sx={{ flexGrow: 1, textAlign: 'center' }}>
                    <Box
                      sx={{
                        display: 'flex',
                        justifyContent: 'center',
                        mb: 2,
                        color: theme.palette.primary.main,
                      }}
                    >
                      {feature.icon}
                    </Box>
                    <Typography gutterBottom variant="h5" component="h3">
                      {feature.title}
                    </Typography>
                    <Typography color="textSecondary">{feature.description}</Typography>
                  </CardContent>
                </Card>
              </motion.div>
            </Grid>
          ))}
        </Grid>
      </motion.div>

      {/* CTA Section */}
      <motion.div
        initial={{ opacity: 0, y: 50 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.8, delay: 0.5 }}
      >
        <Box
          sx={{
            mt: 8,
            mb: 4,
            py: 6,
            px: 4,
            borderRadius: '20px',
            textAlign: 'center',
            background: `linear-gradient(135deg, ${theme.palette.primary.dark} 0%, ${theme.palette.secondary.dark} 100%)`,
          }}
        >
          <Typography variant="h4" component="h2" gutterBottom color="white">
            Ready for Movie Night?
          </Typography>
          <Typography variant="body1" paragraph color="white" sx={{ maxWidth: '600px', mx: 'auto', mb: 4 }}>
            Create your first room now and invite your friends for an unforgettable movie experience.
          </Typography>
          <Button
            variant="contained"
            size="large"
            onClick={handleCreateRoom}
            sx={{
              backgroundColor: 'white',
              color: theme.palette.primary.dark,
              '&:hover': {
                backgroundColor: 'rgba(255, 255, 255, 0.9)',
              },
              borderRadius: '50px',
              px: 4,
            }}
          >
            Get Started
          </Button>
        </Box>
      </motion.div>
    </Box>
  );
};

export default Home;
