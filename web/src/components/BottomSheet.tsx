import { useEffect, type ReactNode } from 'react';
import { X } from 'lucide-react';

interface BottomSheetProps {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  children: ReactNode;
}

export function BottomSheet({ open, onClose, title, subtitle, children }: BottomSheetProps) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-end justify-center bg-slate-950/45 backdrop-blur-sm animate-fade-in dark:bg-black/75"
      onClick={onClose}
      role="dialog"
      aria-modal="true"
      aria-label={title}
    >
      <div
        className="w-full max-w-lg rounded-t-3xl border-t border-[var(--lz-border-strong)] bg-lz-bg px-5 pb-6 pt-3 shadow-2xl animate-sheet-up dark:bg-[#0E0E11] safe-bottom"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mx-auto mb-3 h-1 w-10 rounded-full bg-slate-300 dark:bg-white/15" />
        <div className="mb-4 flex items-center justify-between gap-3">
          <div className="min-w-0">
            <h2 className="text-base font-semibold text-lz-text">{title}</h2>
            {subtitle && <p className="mt-0.5 truncate text-xs text-lz-secondary">{subtitle}</p>}
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="关闭"
            className="tactile flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-[var(--lz-border)] bg-lz-surface text-lz-secondary hover:text-lz-text dark:bg-[#18181B]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="oled-scroll max-h-[72dvh]">{children}</div>
      </div>
    </div>
  );
}
