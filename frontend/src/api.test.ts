// Runtime validation coverage for API errors and session expiry.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError, getApi, mutateApi } from './api';

const tokenStorage = new Map<string, string>();
const dispatchEvent = vi.fn();

beforeEach(() => {
  tokenStorage.clear();
  vi.stubGlobal('sessionStorage', {
    getItem: (key: string) => tokenStorage.get(key) ?? null,
    setItem: (key: string, value: string) => tokenStorage.set(key, value),
    removeItem: (key: string) => tokenStorage.delete(key),
  });
  vi.stubGlobal('window', { dispatchEvent });
  vi.stubGlobal('crypto', { randomUUID: () => '00000000-0000-4000-8000-000000000001' });
  dispatchEvent.mockClear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('API errors', () => {
  it('surfaces a missing endpoint instead of returning example data', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Rota indisponível.' }), { status: 404 }),
    ));

    await expect(getApi('/missing')).rejects.toMatchObject({
      name: 'ApiError',
      message: 'Rota indisponível.',
      status: 404,
    });
  });

  it('reports network failure explicitly', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')));

    await expect(getApi('/offline')).rejects.toMatchObject({
      name: 'ApiError',
      message: 'Não foi possível conectar ao serviço. Verifique a disponibilidade da API.',
      status: 0,
    });
  });

  it('clears the session and notifies the app when the API returns 401', async () => {
    tokenStorage.set('campoconecta.dev.token', 'expired');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Token expirado.' }), { status: 401 }),
    ));

    await expect(getApi('/private')).rejects.toBeInstanceOf(ApiError);

    expect(tokenStorage.has('campoconecta.dev.token')).toBe(false);
    expect(dispatchEvent).toHaveBeenCalledWith(expect.objectContaining({ type: 'campoconecta:unauthorized' }));
  });

  it('does not present a failed write as successful', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: 'Dados inválidos.' }), { status: 422 }),
    ));

    await expect(mutateApi('POST', '/items', {})).rejects.toMatchObject({
      message: 'Dados inválidos.',
      status: 422,
    });
  });
});
