import { beforeEach, describe, expect, it } from 'vitest';
import {
  bootstrapTokenFromUrl,
  clearToken,
  getStoredSensitivity,
  getStoredToken,
  saveSensitivity,
  saveToken,
  TOKEN_STORAGE_KEY,
} from './auth';

describe('auth token bootstrap & storage', () => {
  beforeEach(() => {
    window.localStorage.clear();
    window.history.replaceState(null, '', '/');
  });

  it('reads ?token= from URL, stores it in localStorage, and strips token from URL', () => {
    window.history.replaceState(null, '', '/?token=k9x2m7&tab=remote#top');
    const token = bootstrapTokenFromUrl();

    expect(token).toBe('k9x2m7');
    expect(window.localStorage.getItem(TOKEN_STORAGE_KEY)).toBe('k9x2m7');
    expect(window.location.search).toBe('?tab=remote');
    expect(window.location.hash).toBe('#top');
  });

  it('falls back to persisted token when URL has no token param', () => {
    saveToken('saved99');
    window.history.replaceState(null, '', '/');

    expect(bootstrapTokenFromUrl()).toBe('saved99');
    expect(getStoredToken()).toBe('saved99');

    clearToken();
    expect(getStoredToken()).toBeNull();
  });

  it('persists and clamps touchpad sensitivity cleanly', () => {
    expect(getStoredSensitivity()).toBe(1.5);
    saveSensitivity(2.2);
    expect(getStoredSensitivity()).toBe(2.2);
  });
});
