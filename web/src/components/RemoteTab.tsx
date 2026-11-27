import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import {
  Camera,
  Captions,
  FastForward,
  Gauge,
  Loader2,
  Maximize,
  Minimize,
  Minus,
  Music,
  Pause,
  Play,
  Plus,
  RotateCcw,
  RotateCw,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
} from 'lucide-react';
import type { CommandAction, PlayerState } from '../types/protocol';
import { clamp, formatSeekDelta, formatTime } from '../utils/format';
import { hapticDouble, hapticHeavy, hapticTap } from '../utils/haptics';

interface RemoteTabProps {
  playerState: PlayerState;
  displayPosition: number;
  setDisplayPosition: (pos: number) => void;
  skipOpSeconds: number;
  screenshotLoading: boolean;
  onSendCommand: (
    action: CommandAction,
    payload?: Record<string, unknown>,
    options?: { silent?: boolean },
  ) => Promise<unknown>;
  onSendFireAndForget: (action: CommandAction, payload?: Record<string, unknown>) => void;
  onCaptureScreenshot: () => void;
  onOpenSubtitles: () => void;
  onOpenAudio: () => void;
  onOpenSpeed: () => void;
}

interface GestureHud {
  kind: 'seek' | 'volume' | 'speed' | 'play';
  label: string;
}

export function RemoteTab({
  playerState,
  displayPosition,
  setDisplayPosition,
  skipOpSeconds,
  screenshotLoading,
  onSendCommand,
  onSendFireAndForget,
  onCaptureScreenshot,
  onOpenSubtitles,
  onOpenAudio,
  onOpenSpeed,
}: RemoteTabProps) {
  const { capabilities, duration, paused, volume, muted, fullscreen, speed } = playerState;

  // Progress bar scrubbing state
  const [scrubbing, setScrubbing] = useState(false);
  const [scrubValue, setScrubValue] = useState(0);

  // Optimistic volume slider state
  const [draggingVolume, setDraggingVolume] = useState<number | null>(null);
  const lastVolSendRef = useRef<number>(0);

  // Gesture Pad state
  const [hud, setHud] = useState<GestureHud | null>(null);
  const [pulseKey, setPulseKey] = useState(0);
  const hudClearTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const longPressTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastTapAtRef = useRef<number>(0);

  const gestureRef = useRef<{
    active: boolean;
    pointerId: number | null;
    startX: number;
    startY: number;
    rectWidth: number;
    rectHeight: number;
    isRightEdge: boolean;
    mode: 'none' | 'seek' | 'volume' | 'speedHold';
    seekDelta: number;
    startVolume: number;
    targetVolume: number;
    savedSpeed: number;
  }>({
    active: false,
    pointerId: null,
    startX: 0,
    startY: 0,
    rectWidth: 300,
    rectHeight: 160,
    isRightEdge: false,
    mode: 'none',
    seekDelta: 0,
    startVolume: 50,
    targetVolume: 50,
    savedSpeed: 1.0,
  });

  useEffect(() => {
    return () => {
      if (hudClearTimerRef.current) clearTimeout(hudClearTimerRef.current);
      if (longPressTimerRef.current) clearTimeout(longPressTimerRef.current);
    };
  }, []);

  const flashHud = (nextHud: GestureHud, durationMs = 650) => {
    if (hudClearTimerRef.current) clearTimeout(hudClearTimerRef.current);
    setHud(nextHud);
    hudClearTimerRef.current = setTimeout(() => {
      setHud(null);
    }, durationMs);
  };

  const clearLongPressTimer = () => {
    if (longPressTimerRef.current) {
      clearTimeout(longPressTimerRef.current);
      longPressTimerRef.current = null;
    }
  };

  const handlePadPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.isPrimary === false) return;
    const rect = e.currentTarget.getBoundingClientRect();
    e.currentTarget.setPointerCapture?.(e.pointerId);

    const relX = (e.clientX - rect.left) / Math.max(rect.width, 1);
    gestureRef.current = {
      active: true,
      pointerId: e.pointerId,
      startX: e.clientX,
      startY: e.clientY,
      rectWidth: Math.max(rect.width, 200),
      rectHeight: Math.max(rect.height, 120),
      isRightEdge: relX >= 0.72,
      mode: 'none',
      seekDelta: 0,
      startVolume: volume,
      targetVolume: volume,
      savedSpeed: speed || 1.0,
    };

    clearLongPressTimer();
    longPressTimerRef.current = setTimeout(() => {
      const g = gestureRef.current;
      if (!g.active || g.mode !== 'none') return;
      g.mode = 'speedHold';
      g.savedSpeed = speed || 1.0;
      hapticHeavy();
      if (hudClearTimerRef.current) clearTimeout(hudClearTimerRef.current);
      setHud({ kind: 'speed', label: '2.0x 倍速中' });
      void onSendCommand('set_speed', { value: 2.0 }, { silent: true });
    }, 350);
  };

  const handlePadPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    const g = gestureRef.current;
    if (!g.active || g.pointerId !== e.pointerId || g.mode === 'speedHold') return;

    const dx = e.clientX - g.startX;
    const dy = e.clientY - g.startY;
    const dist = Math.hypot(dx, dy);

    if (g.mode === 'none' && dist > 12) {
      clearLongPressTimer();
      if (g.isRightEdge && Math.abs(dy) > Math.abs(dx)) {
        g.mode = 'volume';
      } else if (Math.abs(dx) >= Math.abs(dy)) {
        g.mode = 'seek';
      } else {
        // Vertical drag outside right edge -> ignore quietly
        return;
      }
    }

    if (g.mode === 'seek') {
      const delta = clamp(Math.round((dx / g.rectWidth) * 90), -180, 180);
      g.seekDelta = delta;
      if (hudClearTimerRef.current) clearTimeout(hudClearTimerRef.current);
      setHud({ kind: 'seek', label: formatSeekDelta(delta) });
    } else if (g.mode === 'volume') {
      const nextVol = clamp(Math.round(g.startVolume - (dy / g.rectHeight) * 85), 0, 100);
      if (nextVol !== g.targetVolume) {
        g.targetVolume = nextVol;
        if (hudClearTimerRef.current) clearTimeout(hudClearTimerRef.current);
        setHud({ kind: 'volume', label: `音量 ${nextVol}%` });
        const now = Date.now();
        if (now - lastVolSendRef.current >= 85) {
          lastVolSendRef.current = now;
          onSendFireAndForget('set_volume', { mode: 'absolute', value: nextVol });
        }
      }
    }
  };

  const finishPadGesture = (e: ReactPointerEvent<HTMLDivElement>, cancelled: boolean) => {
    const g = gestureRef.current;
    if (!g.active || g.pointerId !== e.pointerId) return;
    g.active = false;
    g.pointerId = null;
    clearLongPressTimer();

    if (g.mode === 'speedHold') {
      hapticTap(12);
      setHud(null);
      void onSendCommand('set_speed', { value: g.savedSpeed || 1.0 }, { silent: true });
      return;
    }

    if (cancelled) {
      setHud(null);
      return;
    }

    if (g.mode === 'seek') {
      if (g.seekDelta !== 0) {
        hapticTap(15);
        void onSendCommand('seek', { mode: 'relative', value: g.seekDelta });
        flashHud({ kind: 'seek', label: formatSeekDelta(g.seekDelta) }, 500);
      } else {
        setHud(null);
      }
      return;
    }

    if (g.mode === 'volume') {
      hapticTap(10);
      onSendFireAndForget('set_volume', { mode: 'absolute', value: g.targetVolume });
      flashHud({ kind: 'volume', label: `音量 ${g.targetVolume}%` }, 500);
      return;
    }

    // Plain tap -> check double-tap for play/pause
    const now = Date.now();
    if (now - lastTapAtRef.current < 280) {
      lastTapAtRef.current = 0;
      hapticDouble();
      setPulseKey((k) => k + 1);
      flashHud({ kind: 'play', label: paused ? '播放' : '暂停' }, 550);
      void onSendCommand('play_pause');
    } else {
      lastTapAtRef.current = now;
    }
  };

  const handleVolumeSliderChange = (nextVal: number) => {
    setDraggingVolume(nextVal);
    const now = Date.now();
    if (now - lastVolSendRef.current >= 70) {
      lastVolSendRef.current = now;
      onSendFireAndForget('set_volume', { mode: 'absolute', value: nextVal });
    }
  };

  const handleVolumeSliderCommit = (nextVal: number) => {
    setDraggingVolume(null);
    onSendFireAndForget('set_volume', { mode: 'absolute', value: nextVal });
  };

  const shownPosition = scrubbing ? scrubValue : displayPosition;
  const shownVolume = draggingVolume ?? volume;
  const progressPercent =
    duration > 0 ? clamp((shownPosition / duration) * 100, 0, 100) : 0;

  const speedLabel = `${(speed || 1).toFixed(2).replace(/\.?0+$/, '')}x`;
  const hasSubtitles = playerState.subtitles.length > 0;
  const hasAudioTracks = playerState.audioTracks.length > 0;

  return (
    <section
      aria-label="遥控面板"
      className="mx-auto flex h-full w-full max-w-md flex-col justify-between gap-2.5 px-3.5 py-2.5"
    >
      {/* 1. Progress Bar Section */}
      <div className="shrink-0">
        {capabilities.bidirectional && duration > 0 ? (
          <div className="rounded-2xl border border-white/[0.08] bg-[#0D0D10] px-3.5 py-2.5">
            <div className="mb-1 flex items-center justify-between text-[11px] font-medium tabular-nums text-zinc-400">
              <span className={scrubbing ? 'text-indigo-300' : 'text-zinc-200'}>
                {formatTime(shownPosition)}
              </span>
              <span>{formatTime(duration)}</span>
            </div>
            <div className="relative flex h-6 items-center">
              <div className="pointer-events-none h-1.5 w-full overflow-hidden rounded-full bg-white/10">
                <div
                  className="h-full rounded-full bg-indigo-400 transition-[width] duration-150"
                  style={{ width: `${progressPercent}%` }}
                />
              </div>
              <input
                type="range"
                aria-label="播放进度条"
                min={0}
                max={Math.max(1, Math.floor(duration))}
                step={1}
                value={Math.floor(shownPosition)}
                disabled={!capabilities.seekAbsolute}
                onPointerDown={() => {
                  setScrubbing(true);
                  setScrubValue(displayPosition);
                }}
                onChange={(e) => {
                  const val = Number(e.target.value);
                  setScrubValue(val);
                  setDisplayPosition(val);
                }}
                onPointerUp={(e) => {
                  const val = Number((e.target as HTMLInputElement).value);
                  setScrubbing(false);
                  hapticTap(12);
                  void onSendCommand('seek', { mode: 'absolute', value: val });
                }}
                onPointerCancel={() => setScrubbing(false)}
                className="oled-slider absolute inset-0 h-full w-full opacity-0"
              />
              <div
                className="pointer-events-none absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-indigo-400 bg-indigo-100 shadow-violet-glow"
                style={{ left: `${progressPercent}%` }}
              />
            </div>
          </div>
        ) : (
          <div className="flex items-center justify-between rounded-2xl border border-white/[0.08] bg-[#0D0D10] px-3.5 py-2">
            <span className="text-xs font-medium text-zinc-300">全局快捷键模式</span>
            <span className="text-[11px] text-zinc-500">手势与按键均可直接遥控</span>
          </div>
        )}
      </div>

      {/* 2. Blind Gesture Pad */}
      <div
        role="region"
        aria-label="盲操手势区"
        onPointerDown={handlePadPointerDown}
        onPointerMove={handlePadPointerMove}
        onPointerUp={(e) => finishPadGesture(e, false)}
        onPointerCancel={(e) => finishPadGesture(e, true)}
        className="relative flex min-h-[112px] flex-1 touch-none flex-col items-center justify-center overflow-hidden rounded-3xl border border-white/[0.08] bg-[#09090C] shadow-soft-ring"
      >
        {/* Subtle right-edge volume guide strip */}
        <div className="pointer-events-none absolute inset-y-4 right-2 w-1 rounded-full bg-white/[0.04]" />

        {/* Quiet corner instructions (ultra-low glare) */}
        <div className="pointer-events-none absolute left-3.5 top-2.5 text-[10px] text-zinc-600">
          ← 快退 / 快进 →
        </div>
        <div className="pointer-events-none absolute right-4 top-2.5 text-[10px] text-zinc-600">
          音量 ↕
        </div>
        <div className="pointer-events-none absolute bottom-2.5 text-[10px] text-zinc-600">
          双击播放/暂停 · 长按 2.0x 倍速
        </div>

        {/* Double-tap pulse visual */}
        {pulseKey > 0 && hud?.kind === 'play' && (
          <span
            key={pulseKey}
            className="pointer-events-none absolute h-20 w-20 rounded-full border-2 border-indigo-400/70 animate-pulse-ring"
          />
        )}

        {/* Live HUD Overlay */}
        {hud ? (
          <div
            className={`pointer-events-none z-10 flex items-center gap-2 rounded-full border px-4 py-2 text-sm font-semibold tabular-nums backdrop-blur-md ${
              hud.kind === 'speed'
                ? 'border-indigo-400/50 bg-indigo-500/25 text-indigo-200 shadow-violet-glow'
                : 'border-white/15 bg-black/80 text-zinc-100'
            }`}
          >
            {hud.kind === 'speed' && <FastForward className="h-4 w-4 animate-pulse" />}
            <span>{hud.label}</span>
          </div>
        ) : (
          <div className="pointer-events-none flex flex-col items-center gap-1 opacity-30">
            <div className="h-1 w-8 rounded-full bg-zinc-500" />
            <span className="text-[11px] tracking-widest text-zinc-500">GESTURE PAD</span>
          </div>
        )}
      </div>

      {/* 3. Anime Quick Action Row */}
      <div className="grid shrink-0 grid-cols-5 gap-2">
        <button
          type="button"
          onClick={() => {
            hapticTap(16);
            void onSendCommand('seek', { mode: 'relative', value: skipOpSeconds });
          }}
          className="tactile flex min-h-[54px] flex-col items-center justify-center gap-0.5 rounded-2xl border border-indigo-400/30 bg-indigo-500/15 px-1 text-indigo-200"
        >
          <span className="text-[11px] font-semibold">跳过 OP</span>
          <span className="text-[10px] tabular-nums text-indigo-300/80">+{skipOpSeconds}s</span>
        </button>

        <button
          type="button"
          onClick={() => {
            hapticTap(12);
            onOpenSubtitles();
          }}
          className="tactile relative flex min-h-[54px] flex-col items-center justify-center gap-1 rounded-2xl border border-white/[0.08] bg-[#121212] text-zinc-200"
        >
          <Captions className="h-4 w-4 text-zinc-300" />
          <span className="text-[11px] font-medium">字幕</span>
          {hasSubtitles && (
            <span className="absolute right-2 top-2 h-1.5 w-1.5 rounded-full bg-indigo-400" />
          )}
        </button>

        <button
          type="button"
          onClick={() => {
            hapticTap(12);
            onOpenAudio();
          }}
          className="tactile relative flex min-h-[54px] flex-col items-center justify-center gap-1 rounded-2xl border border-white/[0.08] bg-[#121212] text-zinc-200"
        >
          <Music className="h-4 w-4 text-zinc-300" />
          <span className="text-[11px] font-medium">音轨</span>
          {hasAudioTracks && (
            <span className="absolute right-2 top-2 h-1.5 w-1.5 rounded-full bg-indigo-400" />
          )}
        </button>

        <button
          type="button"
          onClick={() => {
            hapticTap(14);
            void onSendCommand('toggle_fullscreen');
          }}
          className={`tactile flex min-h-[54px] flex-col items-center justify-center gap-1 rounded-2xl border ${
            fullscreen
              ? 'border-indigo-400/35 bg-indigo-500/15 text-indigo-200'
              : 'border-white/[0.08] bg-[#121212] text-zinc-200'
          }`}
        >
          {fullscreen ? (
            <Minimize className="h-4 w-4" />
          ) : (
            <Maximize className="h-4 w-4 text-zinc-300" />
          )}
          <span className="text-[11px] font-medium">全屏</span>
        </button>

        <button
          type="button"
          disabled={screenshotLoading}
          onClick={() => {
            hapticTap(15);
            onCaptureScreenshot();
          }}
          className="tactile flex min-h-[54px] flex-col items-center justify-center gap-1 rounded-2xl border border-white/[0.08] bg-[#121212] text-zinc-200 disabled:opacity-60"
        >
          {screenshotLoading ? (
            <Loader2 className="h-4 w-4 animate-spin text-indigo-400" />
          ) : (
            <Camera className="h-4 w-4 text-zinc-300" />
          )}
          <span className="text-[11px] font-medium">截图</span>
        </button>
      </div>

      {/* 4. Core Blind-Op Control Cluster ("底部高频金刚区") */}
      <div className="shrink-0 space-y-2.5">
        {/* Main Row: [-10s] — HUGE [Play/Pause] — [+10s] */}
        <div className="flex items-center justify-between gap-3">
          <button
            type="button"
            onClick={() => {
              hapticTap(15);
              void onSendCommand('seek', { mode: 'relative', value: -10 });
            }}
            aria-label="快退 10 秒"
            className="tactile flex h-16 flex-1 items-center justify-center gap-1.5 rounded-2xl border border-white/[0.08] bg-[#121212] text-zinc-200 active:bg-[#1C1C22]"
          >
            <RotateCcw className="h-5 w-5 text-zinc-300" />
            <span className="text-sm font-semibold tabular-nums">-10s</span>
          </button>

          <button
            type="button"
            onClick={() => {
              hapticTap(20);
              void onSendCommand('play_pause');
            }}
            aria-label={paused ? '播放' : '暂停'}
            className="tactile flex h-20 w-20 shrink-0 items-center justify-center rounded-full border border-indigo-300/40 bg-indigo-500/90 text-white shadow-violet-glow active:bg-indigo-500"
          >
            {paused ? (
              <Play className="ml-1 h-9 w-9 fill-current" />
            ) : (
              <Pause className="h-9 w-9 fill-current" />
            )}
          </button>

          <button
            type="button"
            onClick={() => {
              hapticTap(15);
              void onSendCommand('seek', { mode: 'relative', value: 10 });
            }}
            aria-label="快进 10 秒"
            className="tactile flex h-16 flex-1 items-center justify-center gap-1.5 rounded-2xl border border-white/[0.08] bg-[#121212] text-zinc-200 active:bg-[#1C1C22]"
          >
            <span className="text-sm font-semibold tabular-nums">+10s</span>
            <RotateCw className="h-5 w-5 text-zinc-300" />
          </button>
        </div>

        {/* Fine Seek & Speed Row */}
        <div className="grid grid-cols-5 gap-1.5">
          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              void onSendCommand('seek', { mode: 'relative', value: -30 });
            }}
            className="tactile flex h-12 items-center justify-center rounded-xl border border-white/[0.08] bg-[#121212] text-xs font-medium tabular-nums text-zinc-300"
          >
            -30s
          </button>
          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              void onSendCommand('seek', { mode: 'relative', value: -5 });
            }}
            className="tactile flex h-12 items-center justify-center rounded-xl border border-white/[0.08] bg-[#121212] text-xs font-medium tabular-nums text-zinc-300"
          >
            -5s
          </button>
          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              onOpenSpeed();
            }}
            aria-label="倍速设置"
            className="tactile flex h-12 items-center justify-center gap-1 rounded-xl border border-indigo-400/25 bg-[#161622] text-xs font-semibold tabular-nums text-indigo-200"
          >
            <Gauge className="h-3.5 w-3.5 text-indigo-400" />
            <span>{speedLabel}</span>
          </button>
          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              void onSendCommand('seek', { mode: 'relative', value: 5 });
            }}
            className="tactile flex h-12 items-center justify-center rounded-xl border border-white/[0.08] bg-[#121212] text-xs font-medium tabular-nums text-zinc-300"
          >
            +5s
          </button>
          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              void onSendCommand('seek', { mode: 'relative', value: 30 });
            }}
            className="tactile flex h-12 items-center justify-center rounded-xl border border-white/[0.08] bg-[#121212] text-xs font-medium tabular-nums text-zinc-300"
          >
            +30s
          </button>
        </div>

        {/* Episode & Volume Row */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => {
              hapticTap(16);
              void onSendCommand('prev_episode');
            }}
            aria-label="上一集"
            title="上一集"
            className="tactile flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-white/[0.08] bg-[#121212] text-zinc-200"
          >
            <SkipBack className="h-5 w-5" />
          </button>

          <div className="flex h-12 min-w-0 flex-1 items-center gap-1.5 rounded-2xl border border-white/[0.08] bg-[#121212] px-2">
            <button
              type="button"
              onClick={() => {
                hapticTap(14);
                void onSendCommand('toggle_mute');
              }}
              aria-label={muted ? '取消静音' : '静音'}
              className={`tactile flex h-8 w-8 shrink-0 items-center justify-center rounded-xl ${
                muted ? 'bg-rose-500/20 text-rose-400' : 'text-zinc-300'
              }`}
            >
              {muted ? <VolumeX className="h-4 w-4" /> : <Volume2 className="h-4 w-4" />}
            </button>

            <button
              type="button"
              onClick={() => {
                hapticTap(10);
                void onSendCommand('set_volume', { mode: 'relative', value: -5 });
              }}
              aria-label="音量减"
              className="tactile flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-white/[0.05] text-zinc-300"
            >
              <Minus className="h-3.5 w-3.5" />
            </button>

            <input
              type="range"
              aria-label="音量滑块"
              min={0}
              max={100}
              value={shownVolume}
              onChange={(e) => handleVolumeSliderChange(Number(e.target.value))}
              onPointerUp={(e) =>
                handleVolumeSliderCommit(Number((e.target as HTMLInputElement).value))
              }
              onTouchEnd={(e) =>
                handleVolumeSliderCommit(Number((e.target as HTMLInputElement).value))
              }
              className="oled-slider min-w-0 flex-1"
            />

            <button
              type="button"
              onClick={() => {
                hapticTap(10);
                void onSendCommand('set_volume', { mode: 'relative', value: 5 });
              }}
              aria-label="音量加"
              className="tactile flex h-7 w-7 shrink-0 items-center justify-center rounded-lg bg-white/[0.05] text-zinc-300"
            >
              <Plus className="h-3.5 w-3.5" />
            </button>

            <span className="w-7 shrink-0 text-right text-[11px] font-medium tabular-nums text-zinc-400">
              {shownVolume}
            </span>
          </div>

          <button
            type="button"
            onClick={() => {
              hapticTap(16);
              void onSendCommand('next_episode');
            }}
            aria-label="下一集"
            title="下一集"
            className="tactile flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl border border-white/[0.08] bg-[#121212] text-zinc-200"
          >
            <SkipForward className="h-5 w-5" />
          </button>
        </div>
      </div>
    </section>
  );
}
