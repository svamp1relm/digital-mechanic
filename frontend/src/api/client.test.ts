import { afterEach, describe, expect, it, vi } from 'vitest';
import { BackendApi } from './client';

afterEach(() => vi.unstubAllGlobals());

describe('BackendApi', () => {
  it('обращается только к backend /api и не передаёт содержание draft', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ ticket_number: 'T-1', submitted_at: '2026-11-26T09:00:00Z', session: {} }),
    });
    vi.stubGlobal('fetch', fetchMock);

    await new BackendApi().submitDraft('conversation/1', 'draft/1', 7, true);

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/conversations/conversation%2F1/ticket-drafts/draft%2F1/submit',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ revision: 7, confirmed: true }) }),
    );
    expect(fetchMock.mock.calls[0][0]).not.toMatch(/ml|llm|toir/i);
  });

  it('показывает безопасное сообщение сервера без stack trace', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
      ok: false,
      status: 503,
      json: async () => ({ error: { code: 'ML_UNAVAILABLE', message: 'Сервис временно недоступен.', retryable: true, details: null } }),
    }));
    await expect(new BackendApi().listVehicles()).rejects.toMatchObject({
      code: 'ML_UNAVAILABLE',
      message: 'Сервис временно недоступен.',
      retryable: true,
    });
  });
});
