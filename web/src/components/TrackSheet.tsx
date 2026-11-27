import { Check, RefreshCw, RotateCcw } from 'lucide-react';
import type { CommandAction, TrackInfo } from '../types/protocol';
import { formatDelay } from '../utils/format';
import { hapticTap } from '../utils/haptics';
import { BottomSheet } from './BottomSheet';

interface TrackSheetProps {
  open: boolean;
  kind: 'subtitle' | 'audio';
  tracks: TrackInfo[];
  subDelay?: number;
  onClose: () => void;
  onSendCommand: (
    action: CommandAction,
    payload?: Record<string, unknown>,
  ) => Promise<unknown>;
}

export function TrackSheet({
  open,
  kind,
  tracks,
  subDelay = 0,
  onClose,
  onSendCommand,
}: TrackSheetProps) {
  const isSubtitle = kind === 'subtitle';
  const title = isSubtitle ? '字幕设置' : '音轨切换';
  const subtitle = isSubtitle
    ? '选择字幕轨道、循环切换或微调字幕延迟'
    : '选择配音/语言轨道或快速循环切换';

  return (
    <BottomSheet open={open} onClose={onClose} title={title} subtitle={subtitle}>
      <div className="space-y-4">
        {/* Quick Cycle Action */}
        <button
          type="button"
          onClick={() => {
            hapticTap(14);
            void onSendCommand(isSubtitle ? 'cycle_subtitle' : 'cycle_audio');
          }}
          className="tactile flex h-12 w-full items-center justify-center gap-2 rounded-2xl border border-indigo-500/35 bg-indigo-50 text-sm font-medium text-indigo-700 dark:border-indigo-400/35 dark:bg-indigo-500/15 dark:text-indigo-200"
        >
          <RefreshCw className="h-4 w-4" />
          <span>{isSubtitle ? '快速循环切换下一条字幕' : '快速循环切换下一条音轨'}</span>
        </button>

        {/* Subtitle Delay Controls */}
        {isSubtitle && (
          <div className="rounded-2xl border border-[var(--lz-border)] bg-lz-surface p-3.5 shadow-card-subtle">
            <div className="mb-2.5 flex items-center justify-between">
              <span className="text-xs font-medium text-lz-text">字幕时间轴延迟</span>
              <span className="rounded-md bg-lz-elevated px-2 py-0.5 text-xs font-semibold tabular-nums text-indigo-600 dark:text-indigo-300">
                {formatDelay(subDelay)}
              </span>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <button
                type="button"
                onClick={() => {
                  hapticTap(12);
                  void onSendCommand('adjust_subtitle_delay', { delta: -0.1 });
                }}
                className="tactile flex h-11 items-center justify-center rounded-xl border border-[var(--lz-border)] bg-lz-elevated text-xs font-semibold tabular-nums text-lz-text"
              >
                -0.1s
              </button>
              <button
                type="button"
                onClick={() => {
                  hapticTap(12);
                  void onSendCommand('adjust_subtitle_delay', { delta: 0, reset: true });
                }}
                className="tactile flex h-11 items-center justify-center gap-1 rounded-xl border border-[var(--lz-border)] bg-lz-elevated text-xs font-medium text-lz-secondary"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                <span>重置</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  hapticTap(12);
                  void onSendCommand('adjust_subtitle_delay', { delta: 0.1 });
                }}
                className="tactile flex h-11 items-center justify-center rounded-xl border border-[var(--lz-border)] bg-lz-elevated text-xs font-semibold tabular-nums text-lz-text"
              >
                +0.1s
              </button>
            </div>
          </div>
        )}

        {/* Track List */}
        <div>
          <p className="mb-2 text-xs font-medium text-lz-secondary">
            可用轨道 ({tracks.length})
          </p>
          {tracks.length === 0 ? (
            <div className="rounded-2xl border border-[var(--lz-border)] bg-lz-surface p-4 text-center text-xs text-lz-muted">
              当前适配器未上报轨道列表，可使用上方按钮循环切换。
            </div>
          ) : (
            <div className="space-y-1.5">
              {tracks.map((track) => (
                <button
                  key={track.id}
                  type="button"
                  onClick={() => {
                    hapticTap(14);
                    void onSendCommand(isSubtitle ? 'set_subtitle' : 'set_audio', {
                      id: track.id,
                    });
                    onClose();
                  }}
                  className={`tactile flex min-h-[48px] w-full items-center justify-between gap-3 rounded-2xl border px-4 py-2.5 text-left ${
                    track.selected
                      ? 'border-indigo-500/45 bg-indigo-50 text-indigo-700 dark:border-indigo-400/45 dark:bg-indigo-500/15 dark:text-indigo-200'
                      : 'border-[var(--lz-border)] bg-lz-surface text-lz-text shadow-card-subtle'
                  }`}
                >
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium">
                      {track.title || `轨道 #${track.id}`}
                    </p>
                    {track.lang && (
                      <p className="text-[11px] uppercase text-lz-secondary">{track.lang}</p>
                    )}
                  </div>
                  {track.selected && (
                    <Check className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-300" />
                  )}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </BottomSheet>
  );
}
