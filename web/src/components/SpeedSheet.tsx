import { hapticTap } from '../utils/haptics';
import { BottomSheet } from './BottomSheet';

interface SpeedSheetProps {
  open: boolean;
  currentSpeed: number;
  onClose: () => void;
  onSelectSpeed: (speed: number) => void;
}

const SPEED_OPTIONS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0];

export function SpeedSheet({
  open,
  currentSpeed,
  onClose,
  onSelectSpeed,
}: SpeedSheetProps) {
  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="播放倍速"
      subtitle="也可以在手势区长按触发临时 2.0x 倍速"
    >
      <div className="grid grid-cols-3 gap-2.5">
        {SPEED_OPTIONS.map((rate) => {
          const active = Math.abs(currentSpeed - rate) < 0.02;
          return (
            <button
              key={rate}
              type="button"
              onClick={() => {
                hapticTap(14);
                onSelectSpeed(rate);
                onClose();
              }}
              className={`tactile flex h-14 flex-col items-center justify-center rounded-2xl border text-sm font-semibold tabular-nums ${
                active
                  ? 'border-indigo-500/50 bg-indigo-50 text-indigo-700 shadow-violet-glow dark:border-indigo-400/50 dark:bg-indigo-500/20 dark:text-indigo-200'
                  : 'border-[var(--lz-border)] bg-lz-surface text-lz-text shadow-card-subtle'
              }`}
            >
              <span>{rate}x</span>
              {rate === 1.0 && <span className="text-[10px] font-normal text-lz-secondary">标准</span>}
            </button>
          );
        })}
      </div>
    </BottomSheet>
  );
}
