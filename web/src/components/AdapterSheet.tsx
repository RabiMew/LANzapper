import { useEffect, useState } from 'react';
import { Check, Cpu } from 'lucide-react';
import { getAdapters } from '../services/api';
import type { AdapterInfo, AdapterMode } from '../types/protocol';
import { hapticTap } from '../utils/haptics';
import { BottomSheet } from './BottomSheet';

interface AdapterSheetProps {
  open: boolean;
  token: string | null;
  currentMode: AdapterMode;
  activeAdapter: string;
  onClose: () => void;
  onSelectMode: (mode: AdapterMode) => Promise<void>;
}

const ADAPTER_MODES: Array<{ mode: AdapterMode; label: string; desc: string }> = [
  { mode: 'auto', label: '智能自动 (Auto)', desc: '自动优先连接 MPV / PotPlayer / VLC，兜底全局模拟' },
  { mode: 'mpv', label: 'MPV (JSON IPC)', desc: '双向进度、字幕/音轨列表与无焦点后台遥控' },
  { mode: 'potplayer', label: 'PotPlayer', desc: 'Win32 原生消息控制与标题进度读取' },
  { mode: 'vlc', label: 'VLC (HTTP)', desc: '通过 VLC Web 接口双向控制' },
  { mode: 'keysim', label: '全局快捷键模拟', desc: '通杀 B 站、YouTube、Netflix 与任意播放器' },
];

export function AdapterSheet({
  open,
  token,
  currentMode,
  activeAdapter,
  onClose,
  onSelectMode,
}: AdapterSheetProps) {
  const [adapters, setAdapters] = useState<AdapterInfo[]>([]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    void (async () => {
      try {
        const res = await getAdapters(token);
        if (!cancelled) setAdapters(res.adapters);
      } catch {
        // Fallback silently to static list
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [open, token]);

  const isAvailable = (mode: AdapterMode): boolean | null => {
    if (mode === 'auto') return null;
    const found = adapters.find((a) => a.name.toLowerCase() === mode);
    return found ? found.available : null;
  };

  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="播放器控制模式"
      subtitle={`当前生效：${activeAdapter}`}
    >
      <div className="space-y-2">
        {ADAPTER_MODES.map(({ mode, label, desc }) => {
          const selected = currentMode === mode;
          const avail = isAvailable(mode);
          return (
            <button
              key={mode}
              type="button"
              onClick={async () => {
                hapticTap(14);
                await onSelectMode(mode);
                onClose();
              }}
              className={`tactile flex w-full items-center justify-between gap-3 rounded-2xl border p-3.5 text-left ${
                selected
                  ? 'border-indigo-400/45 bg-indigo-500/15'
                  : 'border-white/[0.08] bg-[#121212]'
              }`}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  <Cpu className="h-4 w-4 shrink-0 text-indigo-400" />
                  <span className="text-sm font-medium text-zinc-100">{label}</span>
                  {avail !== null && (
                    <span
                      className={`rounded-full px-1.5 py-0.5 text-[10px] ${
                        avail
                          ? 'bg-emerald-500/15 text-emerald-300'
                          : 'bg-white/[0.06] text-zinc-500'
                      }`}
                    >
                      {avail ? '运行中' : '未检测'}
                    </span>
                  )}
                </div>
                <p className="mt-1 text-[11px] text-zinc-400">{desc}</p>
              </div>
              {selected && <Check className="h-4 w-4 shrink-0 text-indigo-300" />}
            </button>
          );
        })}
      </div>
    </BottomSheet>
  );
}
