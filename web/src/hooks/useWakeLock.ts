import { useCallback, useEffect, useRef, useState } from 'react';

export interface UseWakeLockResult {
  supported: boolean;
  active: boolean;
  desired: boolean;
  toggle: () => Promise<boolean>;
}

export function useWakeLock(): UseWakeLockResult {
  const supported =
    typeof navigator !== 'undefined' &&
    'wakeLock' in navigator &&
    typeof navigator.wakeLock?.request === 'function';

  const [desired, setDesired] = useState(false);
  const [active, setActive] = useState(false);
  const sentinelRef = useRef<WakeLockSentinel | null>(null);

  const acquire = useCallback(async (): Promise<boolean> => {
    if (!supported) return false;
    try {
      const sentinel = await navigator.wakeLock.request('screen');
      sentinelRef.current = sentinel;
      setActive(true);
      sentinel.addEventListener('release', () => {
        if (sentinelRef.current === sentinel) {
          sentinelRef.current = null;
        }
        setActive(false);
      });
      return true;
    } catch {
      setActive(false);
      return false;
    }
  }, [supported]);

  const release = useCallback(async () => {
    const sentinel = sentinelRef.current;
    sentinelRef.current = null;
    setActive(false);
    if (sentinel && !sentinel.released) {
      try {
        await sentinel.release();
      } catch {
        // Ignore release errors
      }
    }
  }, []);

  const toggle = useCallback(async (): Promise<boolean> => {
    if (!supported) return false;
    if (desired) {
      setDesired(false);
      await release();
      return false;
    }
    setDesired(true);
    const ok = await acquire();
    if (!ok) {
      setDesired(false);
    }
    return ok;
  }, [acquire, desired, release, supported]);

  useEffect(() => {
    if (!desired || !supported) return;
    const onVisibilityChange = () => {
      if (document.visibilityState === 'visible' && !sentinelRef.current) {
        void acquire();
      }
    };
    document.addEventListener('visibilitychange', onVisibilityChange);
    return () => {
      document.removeEventListener('visibilitychange', onVisibilityChange);
    };
  }, [acquire, desired, supported]);

  useEffect(() => {
    return () => {
      void release();
    };
  }, [release]);

  return { supported, active, desired, toggle };
}
