import { useCallback, useEffect, useState } from 'react';
import type { ResolvedTheme, ThemeMode } from '../types/protocol';

export const THEME_STORAGE_KEY = 'lanzapper_theme';

export const THEME_META_COLORS: Record<ResolvedTheme, string> = {
  dark: '#000000',
  light: '#F4F6FA',
};

const VALID_THEMES: ReadonlySet<string> = new Set(['system', 'light', 'dark']);
const DARK_MEDIA_QUERY = '(prefers-color-scheme: dark)';

export function normalizeThemeMode(value: unknown): ThemeMode {
  if (typeof value === 'string' && VALID_THEMES.has(value)) {
    return value as ThemeMode;
  }
  return 'system';
}

export function getStoredThemeMode(): ThemeMode {
  if (typeof window === 'undefined') return 'system';
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY);
    return normalizeThemeMode(raw);
  } catch {
    return 'system';
  }
}

export function saveThemeMode(mode: ThemeMode): void {
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, mode);
  } catch {
    // Ignore storage errors in restricted/private mode
  }
}

export function getSystemPrefersDark(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return true;
  }
  return window.matchMedia(DARK_MEDIA_QUERY).matches;
}

export function applyThemeToDocument(resolved: ResolvedTheme): void {
  if (typeof document === 'undefined') return;

  const root = document.documentElement;
  root.classList.remove('light', 'dark');
  root.classList.add(resolved);
  root.setAttribute('data-theme', resolved);
  root.style.colorScheme = resolved;

  let themeColorMeta = document.querySelector<HTMLMetaElement>('meta[name="theme-color"]');
  if (!themeColorMeta && document.head) {
    themeColorMeta = document.createElement('meta');
    themeColorMeta.name = 'theme-color';
    document.head.appendChild(themeColorMeta);
  }
  if (themeColorMeta) {
    themeColorMeta.setAttribute('content', THEME_META_COLORS[resolved]);
  }
}

export interface UseThemeOptions {
  onPersistRemote?: (mode: ThemeMode) => void;
}

export interface UseThemeResult {
  themeMode: ThemeMode;
  resolvedTheme: ResolvedTheme;
  isDark: boolean;
  setThemeMode: (mode: ThemeMode) => void;
  cycleThemeMode: () => ThemeMode;
}

const CYCLE_ORDER: ThemeMode[] = ['system', 'light', 'dark'];

export function useTheme(options: UseThemeOptions = {}): UseThemeResult {
  const { onPersistRemote } = options;

  const [themeMode, setThemeModeState] = useState<ThemeMode>(() => getStoredThemeMode());
  const [systemTheme, setSystemTheme] = useState<ResolvedTheme>(() =>
    getSystemPrefersDark() ? 'dark' : 'light',
  );

  // Live-subscribe to OS prefers-color-scheme changes
  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return;
    }

    const mediaQuery = window.matchMedia(DARK_MEDIA_QUERY);
    setSystemTheme(mediaQuery.matches ? 'dark' : 'light');

    const handleChange = (event: MediaQueryListEvent) => {
      setSystemTheme(event.matches ? 'dark' : 'light');
    };

    if (typeof mediaQuery.addEventListener === 'function') {
      mediaQuery.addEventListener('change', handleChange);
      return () => mediaQuery.removeEventListener('change', handleChange);
    }

    // Legacy Safari fallback
    const legacy = mediaQuery as MediaQueryList & {
      addListener?: (cb: (e: MediaQueryListEvent) => void) => void;
      removeListener?: (cb: (e: MediaQueryListEvent) => void) => void;
    };
    legacy.addListener?.(handleChange);
    return () => legacy.removeListener?.(handleChange);
  }, []);

  const resolvedTheme: ResolvedTheme = themeMode === 'system' ? systemTheme : themeMode;

  useEffect(() => {
    applyThemeToDocument(resolvedTheme);
  }, [resolvedTheme]);

  const setThemeMode = useCallback(
    (next: ThemeMode) => {
      const normalized = normalizeThemeMode(next);
      setThemeModeState(normalized);
      saveThemeMode(normalized);
      onPersistRemote?.(normalized);
    },
    [onPersistRemote],
  );

  const cycleThemeMode = useCallback((): ThemeMode => {
    const idx = CYCLE_ORDER.indexOf(themeMode);
    const next = CYCLE_ORDER[(idx + 1) % CYCLE_ORDER.length];
    setThemeMode(next);
    return next;
  }, [setThemeMode, themeMode]);

  return {
    themeMode,
    resolvedTheme,
    isDark: resolvedTheme === 'dark',
    setThemeMode,
    cycleThemeMode,
  };
}
