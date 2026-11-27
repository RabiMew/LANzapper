import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { THEME_META_COLORS, THEME_STORAGE_KEY, useTheme } from './useTheme';

interface MockMediaQueryController {
  setMatches: (next: boolean) => void;
}

function installMatchMediaMock(initialMatches: boolean): MockMediaQueryController {
  let matches = initialMatches;
  const listeners = new Set<(event: MediaQueryListEvent) => void>();

  const mql = {
    get matches() {
      return matches;
    },
    media: '(prefers-color-scheme: dark)',
    onchange: null,
    addEventListener: vi.fn((type: string, cb: (event: MediaQueryListEvent) => void) => {
      if (type === 'change') listeners.add(cb);
    }),
    removeEventListener: vi.fn((type: string, cb: (event: MediaQueryListEvent) => void) => {
      if (type === 'change') listeners.delete(cb);
    }),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  };

  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn().mockImplementation(() => mql),
  });

  return {
    setMatches(next: boolean) {
      matches = next;
      const evt = { matches: next, media: '(prefers-color-scheme: dark)' } as MediaQueryListEvent;
      for (const cb of listeners) {
        cb(evt);
      }
    },
  };
}

describe('useTheme', () => {
  beforeEach(() => {
    window.localStorage.clear();
    document.documentElement.classList.remove('light', 'dark');
    document.documentElement.removeAttribute('data-theme');
    document.head.innerHTML = '<meta name="theme-color" content="#000000" />';
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('defaults to system mode and follows live matchMedia dark/light transitions', () => {
    const media = installMatchMediaMock(false);

    const { result } = renderHook(() => useTheme());

    expect(result.current.themeMode).toBe('system');
    expect(result.current.resolvedTheme).toBe('light');
    expect(result.current.isDark).toBe(false);
    expect(document.documentElement.classList.contains('light')).toBe(true);
    expect(document.documentElement.classList.contains('dark')).toBe(false);
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
    expect(
      document.querySelector('meta[name="theme-color"]')?.getAttribute('content'),
    ).toBe(THEME_META_COLORS.light);

    // System transitions to dark
    act(() => {
      media.setMatches(true);
    });

    expect(result.current.resolvedTheme).toBe('dark');
    expect(result.current.isDark).toBe(true);
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    expect(document.documentElement.classList.contains('light')).toBe(false);
    expect(document.documentElement.getAttribute('data-theme')).toBe('dark');
    expect(
      document.querySelector('meta[name="theme-color"]')?.getAttribute('content'),
    ).toBe(THEME_META_COLORS.dark);
  });

  it('persists manual override to localStorage and ignores OS changes until set back to system', () => {
    const media = installMatchMediaMock(true);
    const onPersistRemote = vi.fn();

    const { result } = renderHook(() => useTheme({ onPersistRemote }));
    expect(result.current.resolvedTheme).toBe('dark');

    act(() => {
      result.current.setThemeMode('light');
    });

    expect(result.current.themeMode).toBe('light');
    expect(result.current.resolvedTheme).toBe('light');
    expect(window.localStorage.getItem(THEME_STORAGE_KEY)).toBe('light');
    expect(onPersistRemote).toHaveBeenCalledWith('light');
    expect(
      document.querySelector('meta[name="theme-color"]')?.getAttribute('content'),
    ).toBe('#F4F6FA');

    // OS changes should NOT affect explicit light override
    act(() => {
      media.setMatches(true);
    });
    expect(result.current.resolvedTheme).toBe('light');

    // Cycling: light -> dark -> system
    act(() => {
      result.current.cycleThemeMode();
    });
    expect(result.current.themeMode).toBe('dark');
    expect(result.current.resolvedTheme).toBe('dark');
    expect(
      document.querySelector('meta[name="theme-color"]')?.getAttribute('content'),
    ).toBe('#000000');

    act(() => {
      result.current.cycleThemeMode();
    });
    expect(result.current.themeMode).toBe('system');
    expect(result.current.resolvedTheme).toBe('dark');
  });

  it('hydrates stored manual preference from localStorage on mount', () => {
    installMatchMediaMock(true);
    window.localStorage.setItem(THEME_STORAGE_KEY, 'light');

    const { result } = renderHook(() => useTheme());
    expect(result.current.themeMode).toBe('light');
    expect(result.current.resolvedTheme).toBe('light');
    expect(document.documentElement.getAttribute('data-theme')).toBe('light');
  });
});
