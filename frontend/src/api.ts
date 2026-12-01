export type ApiResult<T> = {
  data: T;
};

export type TokenClaims = {
  sub: string;
  papel: 'gestor' | 'escola' | 'produtor';
  instituicaoId?: string;
  produtorId?: string;
};

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

const TOKEN_KEY = 'campoconecta.dev.token';

export function getToken(): string | null {
  return sessionStorage.getItem(TOKEN_KEY);
}

export function decodeToken(token: string): TokenClaims | null {
  try {
    const payload = token.split('.')[1];
    if (!payload) return null;
    const normalized = payload.replace(/-/g, '+').replace(/_/g, '/');
    const decoded = JSON.parse(atob(normalized)) as TokenClaims;
    return decoded;
  } catch {
    return null;
  }
}

export async function issueDevelopmentToken(
  role: TokenClaims['papel'],
  identityId: string,
): Promise<string> {
  const isProducer = role === 'produtor';
  const endpoint = isProducer ? '/produtor/token' : '/prefeitura/token';
  const body: TokenClaims = isProducer
    ? { sub: identityId, papel: role, produtorId: identityId }
    : { sub: identityId, papel: role, instituicaoId: identityId };

  const response = await sendRequest(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const payload = await readPayload(response);
  if (!response.ok) {
    throw new ApiError(getErrorMessage(payload, 'Não foi possível iniciar a sessão.'), response.status);
  }
  const token = (payload as { token?: string }).token;
  if (!token) throw new ApiError('O serviço de autenticação não retornou um token.', 502);
  sessionStorage.setItem(TOKEN_KEY, token);
  return token;
}

export function clearToken(): void {
  sessionStorage.removeItem(TOKEN_KEY);
}

export async function getApi<T>(path: string): Promise<ApiResult<T>> {
  const response = await sendRequest(path, { headers: requestHeaders() });
  const payload = await readPayload(response);
  if (!response.ok) {
    if (response.status === 401) expireSession();
    throw new ApiError(getErrorMessage(payload, 'Falha ao carregar os dados.'), response.status);
  }
  return { data: payload as T };
}

export async function mutateApi<T>(
  method: 'POST' | 'PATCH',
  path: string,
  body: unknown,
): Promise<T> {
  const response = await sendRequest(path, {
    method,
    headers: {
      ...requestHeaders(),
      'Content-Type': 'application/json',
      'Idempotency-Key': crypto.randomUUID(),
    },
    body: JSON.stringify(body),
  });
  const payload = await readPayload(response);
  if (!response.ok) {
    if (response.status === 401) expireSession();
    throw new ApiError(getErrorMessage(payload, 'A operação não foi concluída.'), response.status);
  }
  return payload as T;
}

function expireSession(): void {
  clearToken();
  window.dispatchEvent(new Event('campoconecta:unauthorized'));
}

function requestHeaders(): HeadersInit {
  const token = getToken();
  return token ? { Authorization: `Bearer ${token}` } : {};
}

async function sendRequest(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  try {
    return await fetch(input, init);
  } catch {
    throw new ApiError('Não foi possível conectar ao serviço. Verifique a disponibilidade da API.', 0);
  }
}

async function readPayload(response: Response): Promise<unknown> {
  const text = await response.text();
  if (!text) return {};
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return { message: text };
  }
}

function getErrorMessage(payload: unknown, fallback: string): string {
  if (typeof payload === 'object' && payload !== null) {
    const item = payload as { detail?: unknown; message?: unknown };
    if (typeof item.detail === 'string') return item.detail;
    if (typeof item.message === 'string') return item.message;
    if (typeof item.detail === 'object' && item.detail !== null) {
      const detail = item.detail as { message?: unknown };
      if (typeof detail.message === 'string') return detail.message;
    }
  }
  return fallback;
}
