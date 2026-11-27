import {
  Crosshair,
  Lightbulb,
  Monitor,
  Moon,
  Settings,
  Sun,
  Timer,
  WifiOff,
} from 'lucide-react';
import type { ConnectionStatus, PlayerState, ThemeMode } from '../types/protocol';
import {
  cleanMediaTitle,
  formatAdapterName,
  formatCountdown,
  formatProcessShortName,
  formatThemeModeLabel,
} from '../utils/format';
import { hapticTap } from '../utils/haptics';

interface TopBarProps {
  status: ConnectionStatus;
  latencyMs: number | null;
  playerState: PlayerState;
  themeMode: ThemeMode;
  wakeLockSupported: boolean;
  wakeLockActive: boolean;
  onCycleTheme: () => void;
  onToggleWakeLock: () => void;
  onOpenAdapterSheet: () => void;
  onOpenSleepSheet: () => void;
  onOpenSettingsSheet: () => void;
  onReconnect: () => void;
}

export function TopBar({
  status,
  latencyMs,
  playerState,
  themeMode,
  wakeLockSupported,
  wakeLockActive,
  onCycleTheme,
  onToggleWakeLock,
  onOpenAdapterSheet,
  onOpenSleepSheet,
  onOpenSettingsSheet,
  onReconnect,
}: TopBarProps) {
  const isOnline = status === 'connected';
  const isReconnecting = status === 'connecting' || status === 'reconnecting';

  const dotColor = isOnline
    ? 'bg-emerald-500 dark:bg-emerald-400'
    : isReconnecting
      ? 'bg-amber-500 dark:bg-amber-400'
      : 'bg-rose-500 dark:bg-rose-400';

  const isBoundProcess =
    playerState.adapter === 'process' && Boolean(playerState.targetProcess);
  const showExtensionBadge =
    playerState.adapter === 'browser' && Boolean(playerState.browserExtensionConnected);
  const showAutoBadge =
    playerState.adapterMode === 'auto' && !isBoundProcess && !showExtensionBadge;

  const adapterLabel = isBoundProcess
    ? formatProcessShortName(playerState.targetProcess)
    : formatAdapterName(playerState.adapter);

  const sleepActive = playerState.sleepTimer.active;
  const sleepBadge = sleepActive
    ? playerState.sleepTimer.mode === 'after_episode'
      ? '本集'
      : formatCountdown(playerState.sleepTimer.remainingSeconds)
    : null;

  const ThemeIcon = themeMode === 'light' ? Sun : themeMode === 'dark' ? Moon : Monitor;

  return (
    <header className="shrink-0 border-b border-[var(--lz-border)] bg-lz-bg/95 px-2.5 pb-2.5 pt-2 backdrop-blur-md safe-top">
      <div className="flex items-center justify-between gap-1.5">
        {/* Left: Status Dot + Adapter / Process Pill */}
        <div className="flex min-w-0 flex-1 items-center">
          <button
            type="button"
            onClick={() => {
              hapticTap(10);
              if (!isOnline) onReconnect();
              else onOpenAdapterSheet();
            }}
            aria-label="连接状态与播放器适配器"
            className="tactile flex min-h-[36px] max-w-full items-center gap-1.5 rounded-full border border-[var(--lz-border)] bg-lz-surface px-2.5 py-1.5 shadow-card-subtle"
          >
            <span className="relative flex h-2 w-2 shrink-0">
              {(isOnline || isReconnecting) && (
                <span
                  className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-55 ${dotColor}`}
                />
              )}
              <span className={`relative inline-flex h-2 w-2 rounded-full ${dotColor}`} />
            </span>

            {isOnline ? (
              <span className="flex min-w-0 items-center gap-1.5 text-xs font-medium text-lz-text">
                {isBoundProcess && (
                  <Crosshair className="h-3 w-3 shrink-0 text-indigo-600 dark:text-indigo-400" />
                )}
                <span className="min-w-0 truncate whitespace-nowrap">{adapterLabel}</span>
                {showExtensionBadge && (
                  <span className="shrink-0 whitespace-nowrap rounded bg-emerald-500/15 px-1 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-300">
                    扩展
                  </span>
                )}
                {showAutoBadge && (
                  <span className="shrink-0 whitespace-nowrap rounded bg-lz-elevated px-1 py-0.5 text-[10px] text-lz-secondary">
                    自动
                  </span>
                )}
                {latencyMs !== null && (
                  <span className="shrink-0 whitespace-nowrap text-[10px] tabular-nums text-lz-muted">
                    {latencyMs}ms
                  </span>
                )}
              </span>
            ) : (
              <span className="flex items-center gap-1 whitespace-nowrap text-xs font-medium text-amber-700 dark:text-amber-300">
                {isReconnecting ? (
                  '重连中…'
                ) : (
                  <>
                    <WifiOff className="h-3 w-3 shrink-0 text-rose-600 dark:text-rose-400" />
                    <span className="text-rose-600 dark:text-rose-300">点击重连</span>
                  </>
                )}
              </span>
            )}
          </button>
        </div>

        {/* Right: Quick Theme + WakeLock + SleepTimer + Settings */}
        <div className="flex shrink-0 items-center gap-1">
          <button
            type="button"
            onClick={() => {
              hapticTap(10);
              onCycleTheme();
            }}
            aria-label={`切换主题，当前：${formatThemeModeLabel(themeMode)}`}
            title={`主题：${formatThemeModeLabel(themeMode)}`}
            className="tactile flex h-9 w-9 items-center justify-center rounded-xl border border-[var(--lz-border)] bg-lz-surface text-lz-secondary shadow-card-subtle hover:text-lz-text"
          >
            <ThemeIcon className="h-4 w-4" />
          </button>

          {wakeLockSupported && (
            <button
              type="button"
              onClick={() => {
                hapticTap(12);
                onToggleWakeLock();
              }}
              aria-label={wakeLockActive ? '关闭屏幕常亮' : '开启屏幕常亮'}
              title={wakeLockActive ? '屏幕常亮已开启' : '保持屏幕常亮'}
              className={`tactile flex h-9 w-9 items-center justify-center rounded-xl border ${
                wakeLockActive
                  ? 'border-indigo-500/45 bg-indigo-50 text-indigo-600 dark:border-indigo-400/40 dark:bg-indigo-500/20 dark:text-indigo-300'
                  : 'border-[var(--lz-border)] bg-lz-surface text-lz-secondary shadow-card-subtle'
              }`}
            >
              <Lightbulb className="h-4 w-4" />
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              onOpenSleepSheet();
            }}
            aria-label="定时休眠设置"
            className={`tactile flex h-9 min-w-[36px] items-center justify-center gap-1 rounded-xl border px-2 ${
              sleepActive
                ? 'border-indigo-500/45 bg-indigo-50 text-indigo-700 dark:border-indigo-400/45 dark:bg-indigo-500/20 dark:text-indigo-200'
                : 'border-[var(--lz-border)] bg-lz-surface text-lz-secondary shadow-card-subtle'
            }`}
          >
            <Timer className="h-4 w-4 shrink-0" />
            {sleepBadge && (
              <span className="text-[11px] font-medium tabular-nums">{sleepBadge}</span>
            )}
          </button>

          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              onOpenSettingsSheet();
            }}
            aria-label="设置与连接二维码"
            title="设置与连接二维码"
            className="tactile flex h-9 w-9 items-center justify-center rounded-xl border border-[var(--lz-border)] bg-lz-surface text-lz-secondary shadow-card-subtle hover:text-lz-text"
          >
            <Settings className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Media Title Row */}
      <div className="mt-2 flex items-center justify-between gap-2 px-0.5">
        <p
          className="truncate text-xs font-medium text-lz-secondary dark:text-zinc-300"
          title={cleanMediaTitle(playerState.title)}
        >
          {cleanMediaTitle(playerState.title)}
        </p>
        {playerState.speed !== 1 && (
          <span className="shrink-0 rounded-md border border-indigo-500/30 bg-indigo-50 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-indigo-700 dark:border-indigo-400/30 dark:bg-indigo-500/15 dark:text-indigo-300">
            {playerState.speed.toFixed(2).replace(/\.?0+$/, '')}x
          </span>
        )}
      </div>
    </header>
  );
}
