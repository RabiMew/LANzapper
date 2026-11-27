import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ApiError,
  buildAuthedAssetUrl,
  getConfig,
  getHealth,
  parseProcessInfo,
  patchConfig,
  selectProcess,
  verifyAuth,
} from '../services/api';
import {
  bootstrapTokenFromUrl,
  clearToken,
  getStoredSensitivity,
  saveSensitivity,
  saveToken,
} from '../services/auth';
import { LanZapperWsClient } from '../services/wsClient';
import {
  DEFAULT_PLAYER_STATE,
  type AdapterMode,
  type CommandAction,
  type ConnectionStatus,
  type PlayerState,
  type PowerAction,
  type ScreenshotResult,
  type SelectProcessTarget,
  type SleepTimerMode,
  type ThemeMode,
  type WsCommandResult,
} from '../types/protocol';

export interface ToastMessage {
  id: number;
  text: string;
  tone?: 'info' | 'success' | 'error';
}

export function useLanZapper() {
  const [token, setToken] = useState<string | null>(() => bootstrapTokenFromUrl());
  const [requireAuth, setRequireAuth] = useState<boolean>(true);
  const [authReady, setAuthReady] = useState<boolean>(false);
  const [needsAuth, setNeedsAuth] = useState<boolean>(false);
  const [authError, setAuthError] = useState<string | null>(null);

  const [connectionStatus, setConnectionStatus] = useState<ConnectionStatus>('connecting');
  const [latencyMs, setLatencyMs] = useState<number | null>(null);
  const [playerState, setPlayerState] = useState<PlayerState>(DEFAULT_PLAYER_STATE);
  const [displayPosition, setDisplayPosition] = useState<number>(0);

  const [skipOpSeconds, setSkipOpSeconds] = useState<number>(85);
  const [touchpadSensitivity, setTouchpadSensitivityState] = useState<number>(() =>
    getStoredSensitivity(),
  );

  const [screenshot, setScreenshot] = useState<ScreenshotResult | null>(null);
  const [screenshotLoading, setScreenshotLoading] = useState<boolean>(false);
  const [toast, setToast] = useState<ToastMessage | null>(null);

  const toastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const toastIdRef = useRef(0);
  const wsClientRef = useRef<LanZapperWsClient | null>(null);
  const tokenRef = useRef<string | null>(token);
  tokenRef.current = token;

  const showToast = useCallback((text: string, tone: ToastMessage['tone'] = 'info') => {
    if (toastTimerRef.current) {
      clearTimeout(toastTimerRef.current);
    }
    const id = ++toastIdRef.current;
    setToast({ id, text, tone });
    toastTimerRef.current = setTimeout(() => {
      setToast((current) => (current?.id === id ? null : current));
    }, 2400);
  }, []);

  const handleUnauthorized = useCallback(() => {
    clearToken();
    setToken(null);
    setNeedsAuth(true);
    setConnectionStatus('unauthorized');
  }, []);

  const loadConfig = useCallback(
    async (activeToken: string | null) => {
      try {
        const cfg = await getConfig(activeToken);
        if (Number.isFinite(cfg.skipOpSeconds) && cfg.skipOpSeconds > 0) {
          setSkipOpSeconds(cfg.skipOpSeconds);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
        }
      }
    },
    [handleUnauthorized],
  );

  // Initialize WebSocket client instance once
  const wsClient = useMemo(() => {
    const client = new LanZapperWsClient({
      onStatusChange: (nextStatus) => {
        setConnectionStatus(nextStatus);
        if (nextStatus === 'connected') {
          void loadConfig(tokenRef.current);
        }
      },
      onLatency: (ms) => setLatencyMs(ms),
      onUnauthorized: () => {
        setAuthError('令牌已失效，请重新输入 PIN 码或扫码连接');
        handleUnauthorized();
      },
      onStateSync: (incoming) => {
        setPlayerState((prev) => {
          const hasTargetProcess = Object.prototype.hasOwnProperty.call(incoming, 'targetProcess');
          const parsedTarget = hasTargetProcess
            ? incoming.targetProcess
              ? parseProcessInfo(incoming.targetProcess)
              : null
            : prev.targetProcess;

          const next: PlayerState = {
            ...prev,
            ...incoming,
            capabilities: {
              ...prev.capabilities,
              ...(incoming.capabilities ?? {}),
            },
            sleepTimer: {
              ...prev.sleepTimer,
              ...(incoming.sleepTimer ?? {}),
            },
            subtitles: Array.isArray(incoming.subtitles) ? incoming.subtitles : prev.subtitles,
            audioTracks: Array.isArray(incoming.audioTracks)
              ? incoming.audioTracks
              : prev.audioTracks,
            targetProcess: parsedTarget,
            browserExtensionConnected:
              typeof incoming.browserExtensionConnected === 'boolean'
                ? incoming.browserExtensionConnected
                : prev.browserExtensionConnected,
          };
          return next;
        });
        if (typeof incoming.position === 'number' && Number.isFinite(incoming.position)) {
          setDisplayPosition(incoming.position);
        }
      },
    });
    wsClientRef.current = client;
    return client;
  }, [handleUnauthorized, loadConfig]);

  // Bootstrap health & auth check
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const health = await getHealth();
        if (cancelled) return;
        setRequireAuth(health.requireAuth);
        if (!health.requireAuth) {
          setNeedsAuth(false);
          setAuthReady(true);
          wsClient.connect(tokenRef.current);
          return;
        }
        if (tokenRef.current) {
          setNeedsAuth(false);
          setAuthReady(true);
          wsClient.connect(tokenRef.current);
        } else {
          setNeedsAuth(true);
          setAuthReady(true);
          setConnectionStatus('unauthorized');
        }
      } catch {
        if (cancelled) return;
        setAuthReady(true);
        if (tokenRef.current) {
          setNeedsAuth(false);
          wsClient.connect(tokenRef.current);
        } else {
          setNeedsAuth(true);
          setConnectionStatus('disconnected');
        }
      }
    })();

    return () => {
      cancelled = true;
      wsClient.dispose();
      if (toastTimerRef.current) {
        clearTimeout(toastTimerRef.current);
      }
    };
  }, [wsClient]);

  // Smooth local playback position tick while playing
  useEffect(() => {
    if (
      connectionStatus !== 'connected' ||
      playerState.paused ||
      !playerState.capabilities.bidirectional ||
      playerState.duration <= 0
    ) {
      return;
    }
    const timer = setInterval(() => {
      setDisplayPosition((pos) => {
        const next = pos + 0.5 * (playerState.speed || 1);
        return Math.min(playerState.duration, next);
      });
    }, 500);
    return () => clearInterval(timer);
  }, [
    connectionStatus,
    playerState.paused,
    playerState.capabilities.bidirectional,
    playerState.duration,
    playerState.speed,
  ]);

  const submitAuth = useCallback(
    async (credentials: { pin?: string; token?: string }): Promise<boolean> => {
      setAuthError(null);
      try {
        const result = await verifyAuth(credentials);
        if (result.ok && result.token) {
          saveToken(result.token);
          setToken(result.token);
          setNeedsAuth(false);
          wsClient.connect(result.token);
          showToast('已连接到电脑端', 'success');
          return true;
        }
        setAuthError(result.error || 'PIN 码或令牌不正确');
        return false;
      } catch (err) {
        const message = err instanceof ApiError ? err.message : '无法连接电脑端服务';
        setAuthError(message);
        return false;
      }
    },
    [showToast, wsClient],
  );

  const logout = useCallback(() => {
    wsClient.disconnect();
    clearToken();
    setToken(null);
    setAuthError(null);
    setNeedsAuth(true);
  }, [wsClient]);

  const sendCommand = useCallback(
    async (
      action: CommandAction,
      payload: Record<string, unknown> = {},
      options: { silent?: boolean } = {},
    ): Promise<WsCommandResult | null> => {
      try {
        const res = await wsClient.sendCommand(action, payload);
        if (!res.ok && !options.silent) {
          showToast(res.error || '操作失败', 'error');
        }
        return res;
      } catch (err) {
        if (!options.silent) {
          showToast(err instanceof Error ? err.message : '指令发送失败', 'error');
        }
        return null;
      }
    },
    [showToast, wsClient],
  );

  const sendFireAndForget = useCallback(
    (action: CommandAction, payload: Record<string, unknown> = {}) => {
      wsClient.sendFireAndForget(action, payload);
    },
    [wsClient],
  );

  const reconnectNow = useCallback(() => {
    wsClient.reconnectNow();
    showToast('正在重新连接…', 'info');
  }, [showToast, wsClient]);

  const captureScreenshot = useCallback(async () => {
    if (screenshotLoading) return;
    setScreenshotLoading(true);
    try {
      const res = await sendCommand('screenshot');
      if (res?.ok && res.data) {
        const rawUrl = typeof res.data.url === 'string' ? res.data.url : '';
        const filename =
          typeof res.data.filename === 'string' ? res.data.filename : 'screenshot.png';
        if (rawUrl) {
          setScreenshot({
            filename,
            url: buildAuthedAssetUrl(rawUrl, tokenRef.current),
            path: typeof res.data.path === 'string' ? res.data.path : undefined,
          });
          showToast('截图已保存', 'success');
        } else {
          showToast('截图已保存至电脑', 'success');
        }
      }
    } finally {
      setScreenshotLoading(false);
    }
  }, [screenshotLoading, sendCommand, showToast]);

  const updateSkipOpSeconds = useCallback(
    async (seconds: number) => {
      const clamped = Math.max(5, Math.min(300, Math.round(seconds)));
      setSkipOpSeconds(clamped);
      try {
        await patchConfig(tokenRef.current, { skipOpSeconds: clamped });
        showToast(`跳过 OP 时长已设为 +${clamped}s`, 'success');
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
        } else {
          showToast('保存配置失败', 'error');
        }
      }
    },
    [handleUnauthorized, showToast],
  );

  const syncThemeConfig = useCallback((theme: ThemeMode) => {
    if (!tokenRef.current && requireAuth) return;
    void patchConfig(tokenRef.current, { theme }).catch(() => {
      // Theme is always saved locally; remote sync is best-effort
    });
  }, [requireAuth]);

  const setTouchpadSensitivity = useCallback((value: number) => {
    const clamped = Math.max(0.5, Math.min(3.0, Math.round(value * 10) / 10));
    setTouchpadSensitivityState(clamped);
    saveSensitivity(clamped);
  }, []);

  const setAdapterMode = useCallback(
    async (mode: AdapterMode) => {
      const res = await sendCommand('set_adapter', { mode });
      if (res?.ok) {
        showToast('控制模式已切换', 'success');
      }
    },
    [sendCommand, showToast],
  );

  const selectTargetProcess = useCallback(
    async (target: SelectProcessTarget): Promise<boolean> => {
      try {
        const res = await selectProcess(tokenRef.current, target);
        if (!res.ok) {
          showToast('绑定进程失败', 'error');
          return false;
        }
        setPlayerState((prev) => ({
          ...prev,
          targetProcess: res.selected,
          adapterMode: res.mode ?? (target.pid === null ? 'auto' : 'process'),
          adapter: target.pid === null ? prev.adapter : 'process',
        }));
        if (target.pid === null) {
          showToast('已解除进程绑定，恢复自动模式', 'info');
        } else {
          const label = res.selected?.exeName || target.exeName || `PID ${target.pid}`;
          showToast(`已绑定目标进程：${label}`, 'success');
        }
        return true;
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          handleUnauthorized();
        } else {
          showToast(err instanceof Error ? err.message : '绑定进程失败', 'error');
        }
        return false;
      }
    },
    [handleUnauthorized, showToast],
  );

  const configureSleepTimer = useCallback(
    async (mode: SleepTimerMode, minutes?: number, powerAction: PowerAction = 'sleep') => {
      const payload: Record<string, unknown> = {
        mode,
        powerAction,
        power_action: powerAction,
      };
      if (mode === 'countdown' && minutes) {
        payload.minutes = minutes;
      }
      const res = await sendCommand('set_sleep_timer', payload);
      if (res?.ok) {
        if (mode === 'cancel') {
          showToast('已取消定时任务', 'info');
        } else if (mode === 'after_episode') {
          showToast('已开启：播完本集后执行', 'success');
        } else {
          showToast(`定时已开启：${minutes} 分钟后`, 'success');
        }
      }
      return res;
    },
    [sendCommand, showToast],
  );

  return {
    token,
    requireAuth,
    authReady,
    needsAuth,
    authError,
    connectionStatus,
    latencyMs,
    playerState,
    displayPosition,
    setDisplayPosition,
    skipOpSeconds,
    touchpadSensitivity,
    screenshot,
    setScreenshot,
    screenshotLoading,
    toast,
    showToast,
    submitAuth,
    logout,
    handleUnauthorized,
    sendCommand,
    sendFireAndForget,
    reconnectNow,
    captureScreenshot,
    updateSkipOpSeconds,
    syncThemeConfig,
    setTouchpadSensitivity,
    setAdapterMode,
    selectTargetProcess,
    configureSleepTimer,
  };
}
