import { Download, X } from 'lucide-react';
import type { ScreenshotResult } from '../types/protocol';
import { hapticTap } from '../utils/haptics';

interface ScreenshotModalProps {
  screenshot: ScreenshotResult | null;
  onClose: () => void;
}

export function ScreenshotModal({ screenshot, onClose }: ScreenshotModalProps) {
  if (!screenshot) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/60 p-4 backdrop-blur-md animate-fade-in dark:bg-black/85"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="截图预览"
    >
      <div
        className="w-full max-w-md overflow-hidden rounded-3xl border border-[var(--lz-border-strong)] bg-lz-surface shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-[var(--lz-border)] px-4 py-3">
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-lz-text">名场面截图</h3>
            <p className="truncate text-[11px] text-lz-secondary">{screenshot.filename}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭截图预览"
            className="tactile flex h-8 w-8 items-center justify-center rounded-full border border-[var(--lz-border)] bg-lz-elevated text-lz-secondary"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="bg-slate-900 p-3 dark:bg-black">
          <img
            src={screenshot.url}
            alt={screenshot.filename}
            className="max-h-[55dvh] w-full rounded-xl object-contain"
          />
        </div>

        <div className="flex items-center gap-3 border-t border-[var(--lz-border)] p-4">
          <a
            href={screenshot.url}
            download={screenshot.filename}
            onClick={() => hapticTap(15)}
            className="tactile flex h-12 flex-1 items-center justify-center gap-2 rounded-2xl bg-indigo-600 text-sm font-medium text-white shadow-violet-glow dark:bg-indigo-500/90"
          >
            <Download className="h-4 w-4" />
            <span>保存到手机</span>
          </a>
          <button
            type="button"
            onClick={() => {
              hapticTap(10);
              onClose();
            }}
            className="tactile flex h-12 items-center justify-center rounded-2xl border border-[var(--lz-border)] bg-lz-elevated px-5 text-sm font-medium text-lz-text"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
