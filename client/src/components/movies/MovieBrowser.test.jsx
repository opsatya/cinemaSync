import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import MovieBrowser from './MovieBrowser'

vi.mock('../../context/AuthContext', () => ({
  useAuth: () => ({ backendToken: 'fake-token' }),
}))

vi.mock('../../utils/api', () => ({
  getGoogleHealth: vi.fn(),
  getGoogleTokensStatus: vi.fn(),
  getGoogleAuthUrl: vi.fn(),
  fetchDriveVideos: vi.fn(),
}))

import { getGoogleHealth, getGoogleTokensStatus, fetchDriveVideos } from '../../utils/api'

const VIDEOS = [
  { id: 'D1', name: 'Inception.mp4', mimeType: 'video/mp4', size: '1000000000' },
  { id: 'D2', name: 'Interstellar.mkv', mimeType: 'video/x-matroska', size: '2000000000' },
]

beforeEach(() => {
  vi.clearAllMocks()
  getGoogleHealth.mockResolvedValue({ env_ok: true })
  getGoogleTokensStatus.mockResolvedValue(true)
  fetchDriveVideos.mockResolvedValue(VIDEOS)
})

describe('MovieBrowser', () => {
  it('lists Drive videos and selects one to play', async () => {
    const onSelect = vi.fn()
    render(<MovieBrowser onSelectMovie={onSelect} mode="change" />)

    await userEvent.click(await screen.findByRole('button', { name: 'Play Inception.mp4' }))
    expect(onSelect).toHaveBeenCalledWith(VIDEOS[0])
    expect(screen.getByText(/may not play in all browsers/i)).toBeInTheDocument()
  })

  it('uses "Add … to playlist" labels when queuing', async () => {
    render(<MovieBrowser onSelectMovie={() => {}} mode="addToPlaylist" />)
    expect(await screen.findByRole('button', { name: 'Add Inception.mp4 to playlist' })).toBeInTheDocument()
  })

  it('filters by search text', async () => {
    render(<MovieBrowser onSelectMovie={() => {}} />)
    await screen.findByText('Inception.mp4')
    await userEvent.type(screen.getByLabelText('Search your videos'), 'inter')
    expect(screen.queryByText('Inception.mp4')).not.toBeInTheDocument()
    expect(screen.getByText('Interstellar.mkv')).toBeInTheDocument()
  })

  it('asks to connect Google Drive when not connected', async () => {
    getGoogleTokensStatus.mockResolvedValue(false)
    render(<MovieBrowser onSelectMovie={() => {}} />)
    expect(await screen.findByRole('button', { name: 'Connect Google Drive' })).toBeInTheDocument()
    expect(fetchDriveVideos).not.toHaveBeenCalled()
  })

  it('shows reconnect message when the Drive token expired', async () => {
    const err = Object.assign(new Error('Your Google Drive connection has expired. Please reconnect Google Drive.'), { code: 'drive_reauth_required' })
    fetchDriveVideos.mockRejectedValue(err)
    render(<MovieBrowser onSelectMovie={() => {}} />)
    expect(await screen.findByText(/connection has expired/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Connect Google Drive' })).toBeInTheDocument()
  })

  it('shows server errors with a retry button', async () => {
    getGoogleTokensStatus.mockRejectedValueOnce(new Error('The service is temporarily unavailable.'))
    render(<MovieBrowser onSelectMovie={() => {}} />)
    expect(await screen.findByText('The service is temporarily unavailable.')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /retry/i }))
    expect(await screen.findByText('Inception.mp4')).toBeInTheDocument()
  })

  it('explains an empty Drive', async () => {
    fetchDriveVideos.mockResolvedValue([])
    render(<MovieBrowser onSelectMovie={() => {}} />)
    expect(await screen.findByText(/no videos found in your google drive/i)).toBeInTheDocument()
  })
})
