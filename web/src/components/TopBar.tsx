import { Moon, QrCode, Settings, Sun, WifiOff } from 'lucide-react';
import type { ConnectionStatus, PlayerState } from '../types/protocol';
import { cleanMediaTitle, formatAdapterName, formatCountdown } from '../utils/format';
import { hapticTap } from '../utils/haptics';

interface TopBarProps {
  status: ConnectionStatus;
  latencyMs: number | null;
  playerState: PlayerState;
  wakeLockSupported: boolean;
  wakeLockActive: boolean;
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
  wakeLockSupported,
  wakeLockActive,
  onToggleWakeLock,
  onOpenAdapterSheet,
  onOpenSleepSheet,
  onOpenSettingsSheet,
  onReconnect,
}: TopBarProps) {
  const isOnline = status === 'connected';
  const isReconnecting = status === 'connecting' || status === 'reconnecting';

  const dotColor = isOnline
    ? 'bg-emerald-400'
    : isReconnecting
      ? 'bg-amber-400'
      : 'bg-rose-400';

  const adapterLabel = formatAdapterName(playerState.adapter);
  const sleepActive = playerState.sleepTimer.active;
  const sleepBadge = sleepActive
    ? playerState.sleepTimer.mode === 'after_episode'
      ? '本集'
      : formatCountdown(playerState.sleepTimer.remainingSeconds)
    : null;

  return (
    <header className="shrink-0 border-b border-white/[0.08] bg-black/95 px-3 pb-2.5 pt-2 safe-top">
      <div className="flex items-center justify-between gap-2">
        {/* Left: Status Dot + Adapter Pill */}
        <div className="flex min-w-0 items-center gap-2">
          <button
            type="button"
            onClick={() => {
              hapticTap(10);
              if (!isOnline) onReconnect();
              else onOpenAdapterSheet();
            }}
            aria-label="连接状态与播放器适配器"
            className="tactile flex min-h-[36px] items-center gap-2 rounded-full border border-white/[0.08] bg-[#121212] px-3 py-1.5"
          >
            <span className="relative flex h-2.5 w-2.5 shrink-0">
              {(isOnline || isReconnecting) && (
                <span
                  className={`absolute inline-flex h-full w-full animate-ping rounded-full opacity-55 ${dotColor}`}
                />
              )}
              <span className={`relative inline-flex h-2.5 w-2.5 rounded-full ${dotColor}`} />
            </span>

            {isOnline ? (
              <span className="flex items-center gap-1.5 text-xs font-medium text-zinc-200">
                <span>{adapterLabel}</span>
                {playerState.adapterMode === 'auto' && (
                  <span className="rounded bg-white/[0.07] px-1 py-0.5 text-[10px] text-zinc-400">
                    自动
                  </span>
                )}
                {latencyMs !== null && (
                  <span className="text-[10px] tabular-nums text-zinc-500">{latencyMs}ms</span>
                )}
              </span>
            ) : (
              <span className="flex items-center gap-1 text-xs font-medium text-amber-300">
                {isReconnecting ? (
                  '重连中…'
                ) : (
                  <>
                    <WifiOff className="h-3 w-3 text-rose-400" />
                    <span className="text-rose-300">点击重连</span>
                  </>
                )}
              </span>
            )}
          </button>
        </div>

        {/* Right: WakeLock + SleepTimer + Settings/QR */}
        <div className="flex shrink-0 items-center gap-1.5">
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
                  ? 'border-indigo-400/40 bg-indigo-500/20 text-indigo-300'
                  : 'border-white/[0.08] bg-[#121212] text-zinc-400'
              }`}
            >
              <Sun className="h-4 w-4" />
            </button>
          )}

          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              onOpenSleepSheet();
            }}
            aria-label="定时休眠设置"
            className={`tactile flex h-9 items-center justify-center gap-1 rounded-xl border px-2.5 ${
              sleepActive
                ? 'border-indigo-400/45 bg-indigo-500/20 text-indigo-200'
                : 'border-white/[0.08] bg-[#121212] text-zinc-400'
            }`}
          >
            <Moon className="h-4 w-4 shrink-0" />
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
            className="tactile flex h-9 items-center justify-center gap-1 rounded-xl border border-white/[0.08] bg-[#121212] px-2.5 text-zinc-400"
          >
            <QrCode className="h-3.5 w-3.5" />
            <Settings className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Media Title Row */}
      <div className="mt-2 flex items-center justify-between gap-2 px-0.5">
        <p
          className="truncate text-xs font-medium text-zinc-300"
          title={cleanMediaTitle(playerState.title)}
        >
          {cleanMediaTitle(playerState.title)}
        </p>
        {playerState.speed !== 1 && (
          <span className="shrink-0 rounded-md border border-indigo-400/30 bg-indigo-500/15 px-1.5 py-0.5 text-[10px] font-semibold tabular-nums text-indigo-300">
            {playerState.speed.toFixed(2).replace(/\.?0+$/, '')}x
          </span>
        )}
      </div>
    </header>
  );
}
