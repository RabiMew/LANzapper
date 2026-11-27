import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type PointerEvent as ReactPointerEvent,
} from 'react';
import { Keyboard, Send } from 'lucide-react';
import type { CommandAction } from '../types/protocol';
import { hapticTap } from '../utils/haptics';

interface TouchpadTabProps {
  sensitivity: number;
  onSensitivityChange: (value: number) => void;
  onSendCommand: (
    action: CommandAction,
    payload?: Record<string, unknown>,
    options?: { silent?: boolean },
  ) => Promise<unknown>;
  onSendFireAndForget: (action: CommandAction, payload?: Record<string, unknown>) => void;
}

interface ShortcutKey {
  label: string;
  key: string;
  modifiers?: string[];
}

const SHORTCUT_KEYS: ShortcutKey[] = [
  { label: 'Esc', key: 'Escape' },
  { label: 'Enter', key: 'Enter' },
  { label: 'Backspace', key: 'Backspace' },
  { label: 'Space', key: 'Space' },
  { label: 'Tab', key: 'Tab' },
  { label: '↑', key: 'Up' },
  { label: '↓', key: 'Down' },
  { label: '←', key: 'Left' },
  { label: '→', key: 'Right' },
  { label: 'Alt+Tab', key: 'Tab', modifiers: ['Alt'] },
];

interface RippleState {
  id: number;
  x: number;
  y: number;
  label: string;
}

export function TouchpadTab({
  sensitivity,
  onSensitivityChange,
  onSendCommand,
  onSendFireAndForget,
}: TouchpadTabProps) {
  const [textInput, setTextInput] = useState('');
  const [ripple, setRipple] = useState<RippleState | null>(null);

  const pointersRef = useRef<Map<number, { x: number; y: number }>>(new Map());
  const gestureMetaRef = useRef<{
    maxPointers: number;
    startedAt: number;
    movedDistance: number;
    lastMidY: number | null;
  }>({
    maxPointers: 0,
    startedAt: 0,
    movedDistance: 0,
    lastMidY: null,
  });

  const pendingMoveRef = useRef({ dx: 0, dy: 0 });
  const pendingScrollRef = useRef(0);
  const rafIdRef = useRef<number | null>(null);
  const rippleIdRef = useRef(0);

  const flushMotion = () => {
    rafIdRef.current = null;
    const { dx, dy } = pendingMoveRef.current;
    if (dx !== 0 || dy !== 0) {
      pendingMoveRef.current.dx = 0;
      pendingMoveRef.current.dy = 0;
      const moveX = Math.round(dx * sensitivity);
      const moveY = Math.round(dy * sensitivity);
      if (moveX !== 0 || moveY !== 0) {
        onSendFireAndForget('mouse_move', { dx: moveX, dy: moveY });
      }
    }

    const scrollY = pendingScrollRef.current;
    if (Math.abs(scrollY) >= 4) {
      pendingScrollRef.current = 0;
      const notches = Math.round(-scrollY / 18);
      if (notches !== 0) {
        onSendFireAndForget('mouse_scroll', { dx: 0, dy: notches });
      }
    }
  };

  const scheduleFlush = () => {
    if (rafIdRef.current === null) {
      rafIdRef.current = requestAnimationFrame(flushMotion);
    }
  };

  useEffect(() => {
    return () => {
      if (rafIdRef.current !== null) {
        cancelAnimationFrame(rafIdRef.current);
      }
    };
  }, []);

  const triggerRipple = (x: number, y: number, label: string) => {
    const id = ++rippleIdRef.current;
    setRipple({ id, x, y, label });
    setTimeout(() => {
      setRipple((curr) => (curr?.id === id ? null : curr));
    }, 360);
  };

  const getAverageY = (map: Map<number, { x: number; y: number }>): number => {
    let sum = 0;
    for (const pt of map.values()) sum += pt.y;
    return map.size > 0 ? sum / map.size : 0;
  };

  const handlePointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    e.currentTarget.setPointerCapture?.(e.pointerId);
    const map = pointersRef.current;
    if (map.size === 0) {
      gestureMetaRef.current = {
        maxPointers: 1,
        startedAt: Date.now(),
        movedDistance: 0,
        lastMidY: null,
      };
    }
    map.set(e.pointerId, { x: e.clientX, y: e.clientY });
    gestureMetaRef.current.maxPointers = Math.max(gestureMetaRef.current.maxPointers, map.size);
    if (map.size === 2) {
      gestureMetaRef.current.lastMidY = getAverageY(map);
    }
  };

  const handlePointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const map = pointersRef.current;
    const prev = map.get(e.pointerId);
    if (!prev) return;

    const dx = e.clientX - prev.x;
    const dy = e.clientY - prev.y;
    map.set(e.pointerId, { x: e.clientX, y: e.clientY });
    gestureMetaRef.current.movedDistance += Math.hypot(dx, dy);

    if (map.size === 1) {
      pendingMoveRef.current.dx += dx;
      pendingMoveRef.current.dy += dy;
      scheduleFlush();
    } else if (map.size >= 2) {
      const avgY = getAverageY(map);
      if (gestureMetaRef.current.lastMidY !== null) {
        pendingScrollRef.current += avgY - gestureMetaRef.current.lastMidY;
        scheduleFlush();
      }
      gestureMetaRef.current.lastMidY = avgY;
    }
  };

  const handlePointerUpOrCancel = (
    e: ReactPointerEvent<HTMLDivElement>,
    cancelled: boolean,
  ) => {
    const map = pointersRef.current;
    map.delete(e.pointerId);

    if (map.size < 2) {
      gestureMetaRef.current.lastMidY = null;
    }

    if (map.size === 0 && !cancelled) {
      const elapsed = Date.now() - gestureMetaRef.current.startedAt;
      const dist = gestureMetaRef.current.movedDistance;
      const rect = e.currentTarget.getBoundingClientRect();
      const localX = e.clientX - rect.left;
      const localY = e.clientY - rect.top;

      if (gestureMetaRef.current.maxPointers === 1 && elapsed < 240 && dist < 10) {
        hapticTap(12);
        triggerRipple(localX, localY, '左键');
        onSendFireAndForget('mouse_click', { button: 'left' });
      } else if (gestureMetaRef.current.maxPointers >= 2 && elapsed < 280 && dist < 18) {
        hapticTap(16);
        triggerRipple(localX, localY, '右键');
        onSendFireAndForget('mouse_click', { button: 'right' });
      }
    }
  };

  const handleSendText = async (e: FormEvent) => {
    e.preventDefault();
    const content = textInput;
    if (!content.trim()) return;
    hapticTap(12);
    await onSendCommand('send_text', { text: content });
    setTextInput('');
  };

  const handleShortcut = (shortcut: ShortcutKey) => {
    hapticTap(12);
    const payload: Record<string, unknown> = { key: shortcut.key };
    if (shortcut.modifiers && shortcut.modifiers.length > 0) {
      payload.modifiers = shortcut.modifiers;
    }
    void onSendCommand('send_key', payload);
  };

  return (
    <section
      aria-label="虚拟触控板与软键盘"
      className="mx-auto flex h-full w-full max-w-md flex-col gap-2.5 px-3.5 py-2.5"
    >
      {/* Touchpad Canvas */}
      <div
        role="application"
        aria-label="触控板区域"
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={(e) => handlePointerUpOrCancel(e, false)}
        onPointerCancel={(e) => handlePointerUpOrCancel(e, true)}
        className="touchpad-grid relative min-h-[160px] flex-1 touch-none overflow-hidden rounded-3xl border border-[var(--lz-border)] bg-lz-pad shadow-soft-ring"
      >
        <div className="pointer-events-none absolute inset-x-0 top-3 flex justify-center">
          <span className="rounded-full border border-[var(--lz-border)] bg-white/85 px-3 py-1 text-[10px] font-medium text-lz-secondary backdrop-blur-sm dark:bg-black/60 dark:text-zinc-500">
            单指移动/点击 · 双指滚动/右键
          </span>
        </div>

        {ripple && (
          <div
            key={ripple.id}
            style={{ left: ripple.x, top: ripple.y }}
            className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2"
          >
            <div className="h-12 w-12 rounded-full border border-indigo-500/70 bg-indigo-500/20 animate-pulse-ring dark:border-indigo-400/70 dark:bg-indigo-400/20" />
          </div>
        )}
      </div>

      {/* Left / Right Click Buttons + Sensitivity */}
      <div className="shrink-0 space-y-2">
        <div className="grid grid-cols-2 gap-2.5">
          <button
            type="button"
            onClick={() => {
              hapticTap(14);
              onSendFireAndForget('mouse_click', { button: 'left' });
            }}
            className="tactile flex h-12 items-center justify-center rounded-2xl border border-[var(--lz-border)] bg-lz-surface text-sm font-medium text-lz-text shadow-card-subtle active:bg-lz-elevated"
          >
            左键点击
          </button>
          <button
            type="button"
            onClick={() => {
              hapticTap(14);
              onSendFireAndForget('mouse_click', { button: 'right' });
            }}
            className="tactile flex h-12 items-center justify-center rounded-2xl border border-[var(--lz-border)] bg-lz-surface text-sm font-medium text-lz-text shadow-card-subtle active:bg-lz-elevated"
          >
            右键菜单
          </button>
        </div>

        <div className="flex items-center gap-3 rounded-2xl border border-[var(--lz-border)] bg-lz-card px-3.5 py-2 shadow-card-subtle">
          <span className="shrink-0 text-[11px] text-lz-secondary">灵敏度</span>
          <input
            type="range"
            aria-label="触控板灵敏度"
            min={0.5}
            max={3.0}
            step={0.1}
            value={sensitivity}
            onChange={(e) => onSensitivityChange(Number(e.target.value))}
            className="oled-slider flex-1"
          />
          <span className="w-9 shrink-0 text-right text-xs font-medium tabular-nums text-indigo-600 dark:text-indigo-300">
            {sensitivity.toFixed(1)}x
          </span>
        </div>
      </div>

      {/* Soft Keyboard & Shortcut Pills */}
      <div className="shrink-0 space-y-2 rounded-2xl border border-[var(--lz-border)] bg-lz-card p-2.5 shadow-card-subtle">
        <form onSubmit={handleSendText} className="flex items-center gap-2">
          <div className="flex min-w-0 flex-1 items-center gap-2 rounded-xl border border-[var(--lz-border)] bg-lz-elevated px-3 dark:bg-black">
            <Keyboard className="h-4 w-4 shrink-0 text-lz-muted" />
            <input
              type="text"
              aria-label="输入文字发送到电脑"
              placeholder="输入搜索词或文字发送至 PC…"
              value={textInput}
              onChange={(e) => setTextInput(e.target.value)}
              className="h-10 w-full bg-transparent text-xs text-lz-text placeholder:text-lz-muted outline-none"
            />
          </div>
          <button
            type="submit"
            disabled={!textInput.trim()}
            className="tactile flex h-10 shrink-0 items-center gap-1.5 rounded-xl bg-indigo-600 px-3.5 text-xs font-medium text-white disabled:opacity-40 dark:bg-indigo-500/90"
          >
            <Send className="h-3.5 w-3.5" />
            <span>发送</span>
          </button>
        </form>

        <div className="flex flex-wrap gap-1.5">
          {SHORTCUT_KEYS.map((item) => (
            <button
              key={item.label}
              type="button"
              onClick={() => handleShortcut(item)}
              className="tactile flex h-8 min-w-[44px] items-center justify-center rounded-lg border border-[var(--lz-border)] bg-lz-elevated px-2.5 text-[11px] font-medium text-lz-text active:bg-indigo-500/20 active:text-indigo-700 dark:active:text-indigo-200"
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}
