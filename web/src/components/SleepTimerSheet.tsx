import { useEffect, useState } from 'react';
import { MonitorOff, Moon, Power, TimerOff } from 'lucide-react';
import type { PowerAction, SleepTimerMode, SleepTimerState } from '../types/protocol';
import { formatCountdown } from '../utils/format';
import { hapticTap } from '../utils/haptics';
import { BottomSheet } from './BottomSheet';

interface SleepTimerSheetProps {
  open: boolean;
  sleepTimer: SleepTimerState;
  onClose: () => void;
  onConfigure: (
    mode: SleepTimerMode,
    minutes?: number,
    powerAction?: PowerAction,
  ) => Promise<unknown>;
}

const PRESET_MINUTES = [15, 30, 60, 90];

const POWER_ACTIONS: Array<{ id: PowerAction; label: string; icon: typeof Moon }> = [
  { id: 'sleep', label: '休眠', icon: Moon },
  { id: 'screen_off', label: '关屏', icon: MonitorOff },
  { id: 'shutdown', label: '关机', icon: Power },
];

export function SleepTimerSheet({
  open,
  sleepTimer,
  onClose,
  onConfigure,
}: SleepTimerSheetProps) {
  const [powerAction, setPowerAction] = useState<PowerAction>(
    sleepTimer.powerAction || 'sleep',
  );

  useEffect(() => {
    if (sleepTimer.powerAction) {
      setPowerAction(sleepTimer.powerAction);
    }
  }, [sleepTimer.powerAction]);

  const applyPreset = async (mode: SleepTimerMode, minutes?: number) => {
    hapticTap(15);
    await onConfigure(mode, minutes, powerAction);
    onClose();
  };

  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="定时休眠 / 关机"
      subtitle="睡前追番安心入睡，到点自动处理电脑电源"
    >
      <div className="space-y-4">
        {/* Active Timer Banner */}
        {sleepTimer.active && (
          <div className="flex items-center justify-between gap-3 rounded-2xl border border-indigo-500/35 bg-indigo-50 p-3.5 dark:border-indigo-400/35 dark:bg-indigo-500/15">
            <div>
              <p className="text-xs font-semibold text-indigo-800 dark:text-indigo-200">
                {sleepTimer.mode === 'after_episode'
                  ? '已开启：播完本集后执行'
                  : `倒计时剩余：${formatCountdown(sleepTimer.remainingSeconds)}`}
              </p>
              <p className="mt-0.5 text-[11px] text-indigo-700/80 dark:text-indigo-300/80">
                执行动作：
                {POWER_ACTIONS.find((a) => a.id === sleepTimer.powerAction)?.label ?? '休眠'}
              </p>
            </div>
            <button
              type="button"
              onClick={() => void applyPreset('cancel')}
              className="tactile flex h-10 shrink-0 items-center gap-1.5 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 text-xs font-medium text-rose-700 dark:border-rose-400/30 dark:bg-rose-500/15 dark:text-rose-300"
            >
              <TimerOff className="h-3.5 w-3.5" />
              <span>取消</span>
            </button>
          </div>
        )}

        {/* Power Action Selector */}
        <div>
          <p className="mb-2 text-xs font-medium text-lz-secondary">到点后执行动作</p>
          <div className="grid grid-cols-3 gap-2">
            {POWER_ACTIONS.map(({ id, label, icon: Icon }) => {
              const selected = powerAction === id;
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => {
                    hapticTap(10);
                    setPowerAction(id);
                  }}
                  className={`tactile flex h-12 items-center justify-center gap-1.5 rounded-2xl border text-xs font-medium ${
                    selected
                      ? id === 'shutdown'
                        ? 'border-rose-500/45 bg-rose-500/10 text-rose-700 dark:border-rose-400/45 dark:bg-rose-500/15 dark:text-rose-200'
                        : 'border-indigo-500/45 bg-indigo-50 text-indigo-700 dark:border-indigo-400/45 dark:bg-indigo-500/20 dark:text-indigo-200'
                      : 'border-[var(--lz-border)] bg-lz-surface text-lz-text shadow-card-subtle'
                  }`}
                >
                  <Icon className="h-4 w-4" />
                  <span>{label}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Countdown Presets */}
        <div>
          <p className="mb-2 text-xs font-medium text-lz-secondary">定时时长</p>
          <div className="grid grid-cols-2 gap-2.5">
            {PRESET_MINUTES.map((mins) => (
              <button
                key={mins}
                type="button"
                onClick={() => void applyPreset('countdown', mins)}
                className="tactile flex h-12 items-center justify-center rounded-2xl border border-[var(--lz-border)] bg-lz-surface text-sm font-medium text-lz-text shadow-card-subtle active:bg-indigo-500/20"
              >
                {mins} 分钟
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => void applyPreset('after_episode')}
            className="tactile mt-2.5 flex h-12 w-full items-center justify-center gap-2 rounded-2xl border border-indigo-500/35 bg-indigo-50 text-sm font-medium text-indigo-700 dark:border-indigo-400/30 dark:bg-[#141420] dark:text-indigo-200"
          >
            <Moon className="h-4 w-4" />
            <span>播完本集后自动执行</span>
          </button>
        </div>
      </div>
    </BottomSheet>
  );
}
