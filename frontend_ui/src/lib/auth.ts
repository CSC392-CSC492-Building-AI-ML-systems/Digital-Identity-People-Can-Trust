export const AUTH_STORAGE_KEY = 'safebet-auth';

export type AuthSession = {
  token: string;
  username: string;
};

export function readAuthSession(): AuthSession | null {
  const raw = sessionStorage.getItem(AUTH_STORAGE_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as AuthSession;
    if (!parsed?.token || !parsed?.username) return null;
    return parsed;
  } catch {
    return null;
  }
}

export function writeAuthSession(session: AuthSession): void {
  sessionStorage.setItem(AUTH_STORAGE_KEY, JSON.stringify(session));
}

export function clearAuthSession(): void {
  sessionStorage.removeItem(AUTH_STORAGE_KEY);
}

export function logoutUser(): void {
    const auth = readAuthSession();
    clearAuthSession();
    if (auth) {
        void fetch('/api/auth/logout', {
            method: 'POST', headers: { Authorization: `Bearer ${auth.token}` }, keepalive: true,
        }).catch(() => {});
    }
}

export async function registerUser(username: string, password: string): Promise<AuthSession> {
  const response = await fetch('/api/auth/register', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof body.error === 'string' ? body.error : 'Could not register.');
  }
  return { token: body.token, username: body.username };
}

export async function loginUser(username: string, password: string): Promise<AuthSession> {
  const response = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username, password }),
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof body.error === 'string' ? body.error : 'Could not log in.');
  }
  return { token: body.token, username: body.username };
}
