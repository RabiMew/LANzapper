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
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/85 p-4 backdrop-blur-md animate-fade-in"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label="截图预览"
    >
      <div
        className="w-full max-w-md overflow-hidden rounded-3xl border border-white/10 bg-[#121212] shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-white/[0.08] px-4 py-3">
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-zinc-100">名场面截图</h3>
            <p className="truncate text-[11px] text-zinc-400">{screenshot.filename}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭截图预览"
            className="tactile flex h-8 w-8 items-center justify-center rounded-full border border-white/10 bg-[#18181B] text-zinc-400"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="bg-black p-3">
          <img
            src={screenshot.url}
            alt={screenshot.filename}
            className="max-h-[55dvh] w-full rounded-xl object-contain"
          />
        </div>

        <div className="flex items-center gap-3 border-t border-white/[0.08] p-4">
          <a
            href={screenshot.url}
            download={screenshot.filename}
            onClick={() => hapticTap(15)}
            className="tactile flex h-12 flex-1 items-center justify-center gap-2 rounded-2xl bg-indigo-500/90 text-sm font-medium text-white shadow-violet-glow"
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
            className="tactile flex h-12 items-center justify-center rounded-2xl border border-white/10 bg-[#18181B] px-5 text-sm font-medium text-zinc-300"
          >
            关闭
          </button>
        </div>
      </div>
    </div>
  );
}
