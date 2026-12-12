import { describe, it, expect, vi, afterEach } from 'vitest'
import { request, ApiError, setSessionInvalidHandler, probeStreamError } from './api'

const respond = (status, body, isJson = true) =>
  vi.fn().mockResolvedValue({
    ok: status >= 200 && status < 300,
    status,
    text: () => Promise.resolve(isJson ? JSON.stringify(body) : body),
    json: () => Promise.resolve(body),
  })

afterEach(() => {
  vi.restoreAllMocks()
  setSessionInvalidHandler(null)
})

describe('request()', () => {
  it('returns parsed JSON on success and sends the bearer token', async () => {
    globalThis.fetch = respond(200, { success: true, rooms: [] })
    await expect(request('/rooms/my-rooms', { token: 'abc' })).resolves.toEqual({ success: true, rooms: [] })
    expect(globalThis.fetch.mock.calls[0][1].headers.Authorization).toBe('Bearer abc')
  })

  it('throws the server message and code', async () => {
    globalThis.fetch = respond(409, { success: false, message: 'Connect your Google Drive first.', code: 'drive_not_connected' })
    const err = await request('/x').catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err.message).toBe('Connect your Google Drive first.')
    expect(err.code).toBe('drive_not_connected')
    expect(err.status).toBe(409)
  })

  it('turns a proxy HTML error page into a friendly message', async () => {
    globalThis.fetch = respond(502, '<html>Bad Gateway</html>', false)
    const err = await request('/x').catch((e) => e)
    expect(err.message).toMatch(/server is not responding/i)
  })

  it('reports network failures clearly', async () => {
    globalThis.fetch = vi.fn().mockRejectedValue(new TypeError('Failed to fetch'))
    const err = await request('/x').catch((e) => e)
    expect(err.code).toBe('network_error')
    expect(err.message).toMatch(/cannot reach the server/i)
  })

  it('notifies the auth layer when the session expired', async () => {
    const handler = vi.fn()
    setSessionInvalidHandler(handler)
    globalThis.fetch = respond(401, { success: false, message: 'Your session has expired.', code: 'session_expired' })
    await request('/x', { token: 'old' }).catch(() => {})
    expect(handler).toHaveBeenCalledWith('session_expired')
  })
})

describe('probeStreamError()', () => {
  it('returns null when the stream is fine (problem is the file format)', async () => {
    globalThis.fetch = respond(206, {})
    await expect(probeStreamError('/s')).resolves.toBeNull()
  })

  it('returns the backend explanation when the stream fails', async () => {
    globalThis.fetch = respond(409, { success: false, code: 'host_drive_reauth_required', message: "Ask the host to reconnect Google Drive." })
    await expect(probeStreamError('/s')).resolves.toMatchObject({ code: 'host_drive_reauth_required', status: 409 })
  })
})
