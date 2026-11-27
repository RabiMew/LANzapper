import { AlertCircle, CheckCircle2, Info } from 'lucide-react';
import type { ToastMessage } from '../hooks/useLanZapper';

interface ToastProps {
  toast: ToastMessage | null;
}

export function Toast({ toast }: ToastProps) {
  if (!toast) return null;

  const icon =
    toast.tone === 'success' ? (
      <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600 dark:text-emerald-400" />
    ) : toast.tone === 'error' ? (
      <AlertCircle className="h-4 w-4 shrink-0 text-rose-600 dark:text-rose-400" />
    ) : (
      <Info className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-400" />
    );

  return (
    <div
      role="status"
      aria-live="polite"
      className="pointer-events-none fixed left-1/2 top-16 z-50 -translate-x-1/2 animate-fade-in px-4"
    >
      <div className="flex items-center gap-2 rounded-full border border-[var(--lz-border-strong)] bg-white/95 px-4 py-2 text-xs font-medium text-slate-900 shadow-lg backdrop-blur-md dark:border-white/10 dark:bg-[#18181B]/95 dark:text-zinc-100">
        {icon}
        <span className="whitespace-nowrap">{toast.text}</span>
      </div>
    </div>
  );
}
