export const TOKEN_STORAGE_KEY = 'lanzapper_token';
export const SENSITIVITY_STORAGE_KEY = 'lanzapper_touchpad_sensitivity';

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function saveToken(token: string): void {
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

export function clearToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore
  }
}

/**
 * Reads `?token=` from the current URL query string, persists it to localStorage,
 * and cleans the query parameter using `history.replaceState`.
 */
export function bootstrapTokenFromUrl(): string | null {
  if (typeof window === 'undefined') return null;

  const params = new URLSearchParams(window.location.search);
  const urlToken = params.get('token')?.trim();

  if (urlToken) {
    saveToken(urlToken);
    params.delete('token');
    const remaining = params.toString();
    const cleanUrl = `${window.location.pathname}${remaining ? `?${remaining}` : ''}${window.location.hash}`;
    try {
      window.history.replaceState(null, '', cleanUrl);
    } catch {
      // Ignore history restrictions in sandboxed environments
    }
    return urlToken;
  }

  return getStoredToken();
}

export function getStoredSensitivity(): number {
  try {
    const raw = window.localStorage.getItem(SENSITIVITY_STORAGE_KEY);
    if (!raw) return 1.5;
    const parsed = Number.parseFloat(raw);
    if (Number.isFinite(parsed) && parsed >= 0.4 && parsed <= 4.0) {
      return parsed;
    }
  } catch {
    // Ignore
  }
  return 1.5;
}

export function saveSensitivity(value: number): void {
  try {
    window.localStorage.setItem(SENSITIVITY_STORAGE_KEY, String(value));
  } catch {
    // Ignore
  }
}
