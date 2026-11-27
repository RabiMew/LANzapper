import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AppWindow,
  Check,
  Cpu,
  Crosshair,
  Film,
  Globe,
  Info,
  Loader2,
  RefreshCw,
  Search,
  Unlink2,
  Volume2,
  X,
} from 'lucide-react';
import { ApiError, getAdapters, getProcesses } from '../services/api';
import type {
  AdapterInfo,
  AdapterMode,
  ProcessInfo,
  SelectProcessTarget,
} from '../types/protocol';
import {
  formatAdapterName,
  formatProcessCategory,
  formatProcessShortName,
} from '../utils/format';
import { hapticTap } from '../utils/haptics';
import { BottomSheet } from './BottomSheet';

interface AdapterSheetProps {
  open: boolean;
  token: string | null;
  currentMode: AdapterMode;
  activeAdapter: string;
  targetProcess?: ProcessInfo | null;
  browserExtensionConnected?: boolean;
  onClose: () => void;
  onSelectMode: (mode: AdapterMode) => Promise<void>;
  onSelectProcess: (target: SelectProcessTarget) => Promise<boolean>;
  onUnauthorized?: () => void;
}

type SheetTab = 'adapters' | 'processes';

interface AdapterModeMeta {
  mode: AdapterMode;
  label: string;
  desc: string;
}

const ADAPTER_MODES: AdapterModeMeta[] = [
  {
    mode: 'auto',
    label: '自动检测',
    desc: '智能优先连接浏览器扩展 / MPV / PotPlayer / MPC / VLC / Kodi，兜底快捷键',
  },
  {
    mode: 'browser',
    label: '浏览器扩展 / 网页视频',
    desc: 'B 站、YouTube、Netflix 网页视频双向进度、倍速与全屏控制',
  },
  {
    mode: 'mpv',
    label: 'MPV',
    desc: 'JSON IPC 双向进度、字幕/音轨列表与无焦点后台遥控',
  },
  {
    mode: 'potplayer',
    label: 'PotPlayer',
    desc: 'Win32 原生消息控制与标题/进度读取',
  },
  {
    mode: 'mpc',
    label: 'MPC-HC / BE',
    desc: '通过 MPC Web 界面端口 (13579) 双向控制播放与音量',
  },
  {
    mode: 'vlc',
    label: 'VLC',
    desc: '免配置识别 VLC 窗口，开启 Web 接口后支持双向进度与字幕同步',
  },
  {
    mode: 'kodi',
    label: 'Kodi',
    desc: '通过 Kodi JSON-RPC (8080) 控制影音播放与音量',
  },
  {
    mode: 'process',
    label: '指定进程',
    desc: '锁定电脑上任意播放器或浏览器窗口，自动聚焦并独立调音',
  },
  {
    mode: 'keysim',
    label: '全局快捷键',
    desc: '全局媒体键与快捷键模拟，通杀任意前台播放窗口',
  },
];

export function AdapterSheet({
  open,
  token,
  currentMode,
  activeAdapter,
  targetProcess = null,
  browserExtensionConnected = false,
  onClose,
  onSelectMode,
  onSelectProcess,
  onUnauthorized,
}: AdapterSheetProps) {
  const [activeTab, setActiveTab] = useState<SheetTab>('adapters');
  const [adapters, setAdapters] = useState<AdapterInfo[]>([]);
  const [processes, setProcesses] = useState<ProcessInfo[]>([]);
  const [serverSelectedProcess, setServerSelectedProcess] = useState<ProcessInfo | null>(null);
  const [processesLoading, setProcessesLoading] = useState(false);
  const [processesError, setProcessesError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState('');
  const [bindingKey, setBindingKey] = useState<string | null>(null);

  const boundProcess = targetProcess ?? serverSelectedProcess;

  const fetchAdapters = useCallback(async () => {
    try {
      const res = await getAdapters(token);
      setAdapters(res.adapters);
    } catch {
      // Fall back quietly to static adapter definitions
    }
  }, [token]);

  const fetchProcesses = useCallback(async () => {
    setProcessesLoading(true);
    setProcessesError(null);
    try {
      const res = await getProcesses(token);
      setProcesses(res.processes);
      setServerSelectedProcess(res.selected);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        onUnauthorized?.();
        return;
      }
      setProcessesError(err instanceof Error ? err.message : '读取电脑进程列表失败');
    } finally {
      setProcessesLoading(false);
    }
  }, [onUnauthorized, token]);

  useEffect(() => {
    if (!open) return;
    void fetchAdapters();
    void fetchProcesses();
  }, [open, fetchAdapters, fetchProcesses]);

  const filteredProcesses = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return processes;
    return processes.filter((proc) => {
      const catLabel = formatProcessCategory(proc.category).toLowerCase();
      return (
        proc.exeName.toLowerCase().includes(q) ||
        proc.title.toLowerCase().includes(q) ||
        proc.profile.toLowerCase().includes(q) ||
        String(proc.pid).includes(q) ||
        catLabel.includes(q)
      );
    });
  }, [processes, searchQuery]);

  const getAvailabilityPill = (
    mode: AdapterMode,
  ): { text: string; tone: 'emerald' | 'amber' | 'neutral' } | null => {
    if (mode === 'auto') return null;

    const info = adapters.find((a) => a.name.toLowerCase() === mode);
    if (mode === 'browser') {
      const connected = browserExtensionConnected || Boolean(info?.available);
      return connected
        ? { text: '扩展已连', tone: 'emerald' }
        : { text: '快捷键兜底', tone: 'amber' };
    }
    if (mode === 'keysim') {
      return { text: '快捷键兜底', tone: 'neutral' };
    }
    if (mode === 'process') {
      if (boundProcess) {
        return { text: formatProcessShortName(boundProcess), tone: 'emerald' };
      }
      return info?.available
        ? { text: '可用', tone: 'emerald' }
        : { text: '未绑定', tone: 'neutral' };
    }
    if (info) {
      return info.available
        ? { text: '可用', tone: 'emerald' }
        : { text: '未检测到', tone: 'neutral' };
    }
    return null;
  };

  const handleBindProcess = async (proc: ProcessInfo) => {
    const key = `${proc.pid}-${proc.hwnd}`;
    setBindingKey(key);
    hapticTap(14);
    try {
      const ok = await onSelectProcess({
        pid: proc.pid,
        hwnd: proc.hwnd,
        exeName: proc.exeName,
      });
      if (ok) {
        setServerSelectedProcess(proc);
        onClose();
      }
    } finally {
      setBindingKey(null);
    }
  };

  const handleUnbindProcess = async () => {
    setBindingKey('unbind');
    hapticTap(14);
    try {
      const ok = await onSelectProcess({ pid: null });
      if (ok) {
        setServerSelectedProcess(null);
      }
    } finally {
      setBindingKey(null);
    }
  };

  const activeLabel =
    activeAdapter === 'process' && boundProcess
      ? `指定进程 · ${formatProcessShortName(boundProcess)}`
      : formatAdapterName(activeAdapter);

  const renderCategoryIcon = (category: ProcessInfo['category']) => {
    if (category === 'player') return <Film className="h-4 w-4" />;
    if (category === 'browser') return <Globe className="h-4 w-4" />;
    return <AppWindow className="h-4 w-4" />;
  };

  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="播放器控制与目标进程"
      subtitle={`当前生效：${activeLabel}`}
    >
      {/* 2-Tab Segmented Header */}
      <div
        role="tablist"
        aria-label="控制模式与目标进程切换"
        className="mb-3 grid grid-cols-2 gap-1 rounded-2xl border border-[var(--lz-border)] bg-lz-elevated p-1"
      >
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'adapters'}
          onClick={() => {
            hapticTap(10);
            setActiveTab('adapters');
          }}
          className={`tactile flex h-9 items-center justify-center gap-1.5 rounded-xl text-xs font-semibold ${
            activeTab === 'adapters'
              ? 'bg-lz-surface text-indigo-600 shadow-card-subtle dark:text-indigo-300'
              : 'text-lz-secondary hover:text-lz-text'
          }`}
        >
          <Cpu className="h-3.5 w-3.5" />
          <span>控制模式</span>
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'processes'}
          onClick={() => {
            hapticTap(10);
            setActiveTab('processes');
            void fetchProcesses();
          }}
          className={`tactile flex h-9 items-center justify-center gap-1.5 rounded-xl text-xs font-semibold ${
            activeTab === 'processes'
              ? 'bg-lz-surface text-indigo-600 shadow-card-subtle dark:text-indigo-300'
              : 'text-lz-secondary hover:text-lz-text'
          }`}
        >
          <Crosshair className="h-3.5 w-3.5" />
          <span>选择进程</span>
          {boundProcess && (
            <span className="h-1.5 w-1.5 rounded-full bg-emerald-500 dark:bg-emerald-400" />
          )}
        </button>
      </div>

      {activeTab === 'adapters' ? (
        <div className="space-y-2 pb-1">
          {ADAPTER_MODES.map(({ mode, label, desc }) => {
            const selected = currentMode === mode;
            const pill = getAvailabilityPill(mode);
            const pillClasses =
              pill?.tone === 'emerald'
                ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                : pill?.tone === 'amber'
                  ? 'bg-amber-500/15 text-amber-700 dark:text-amber-300'
                  : 'bg-slate-200/80 text-slate-600 dark:bg-white/[0.07] dark:text-zinc-400';

            return (
              <div key={mode} className="space-y-1.5">
                <button
                  type="button"
                  onClick={async () => {
                    hapticTap(14);
                    if (mode === 'process' && !boundProcess) {
                      setActiveTab('processes');
                      void fetchProcesses();
                      return;
                    }
                    await onSelectMode(mode);
                    onClose();
                  }}
                  className={`tactile flex w-full items-center justify-between gap-3 rounded-2xl border p-3.5 text-left ${
                    selected
                      ? 'border-indigo-500/50 bg-indigo-50 dark:border-indigo-400/45 dark:bg-indigo-500/15'
                      : 'border-[var(--lz-border)] bg-lz-surface shadow-card-subtle'
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {mode === 'browser' ? (
                        <Globe className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-400" />
                      ) : mode === 'process' ? (
                        <Crosshair className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-400" />
                      ) : (
                        <Cpu className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-400" />
                      )}
                      <span className="text-sm font-medium text-lz-text">{label}</span>
                      {pill && (
                        <span
                          className={`max-w-[130px] truncate rounded-full px-2 py-0.5 text-[10px] font-medium ${pillClasses}`}
                        >
                          {pill.text}
                        </span>
                      )}
                    </div>
                    <p className="mt-1 text-[11px] leading-relaxed text-lz-secondary">{desc}</p>
                  </div>

                  {selected && (
                    <Check className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-300" />
                  )}
                </button>

                {mode === 'browser' && (
                  <div className="flex items-start gap-2 rounded-xl border border-indigo-500/20 bg-indigo-50/70 px-3 py-2 text-[11px] leading-relaxed text-indigo-900 dark:border-indigo-400/20 dark:bg-indigo-500/10 dark:text-indigo-200/90">
                    <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-indigo-600 dark:text-indigo-400" />
                    <span>
                      在 Chrome / Edge 扩展管理中开启开发者模式并加载项目{' '}
                      <code className="rounded bg-indigo-500/15 px-1 py-0.5 font-mono text-[10px]">
                        extension/
                      </code>{' '}
                      目录，即可解锁 B 站 / YouTube / Netflix 网页视频双向同步控制。
                    </span>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="space-y-3 pb-1">
          {/* Currently Bound Process Card */}
          {boundProcess && (
            <div className="rounded-2xl border border-indigo-500/35 bg-indigo-50 p-3.5 dark:border-indigo-400/40 dark:bg-indigo-500/15">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1.5">
                    <span className="text-[11px] font-semibold text-indigo-700 dark:text-indigo-300">
                      当前已绑定进程
                    </span>
                    <span className="rounded bg-indigo-500/15 px-1.5 py-0.5 font-mono text-[10px] text-indigo-700 dark:text-indigo-200">
                      PID {boundProcess.pid}
                    </span>
                  </div>
                  <p className="mt-1 truncate text-sm font-semibold text-lz-text">
                    {boundProcess.exeName}
                  </p>
                  {boundProcess.title && (
                    <p className="truncate text-[11px] text-lz-secondary">{boundProcess.title}</p>
                  )}
                </div>

                <button
                  type="button"
                  disabled={bindingKey !== null}
                  onClick={() => void handleUnbindProcess()}
                  className="tactile flex h-9 shrink-0 items-center gap-1 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 text-xs font-medium text-rose-700 disabled:opacity-50 dark:border-rose-400/30 dark:bg-rose-500/15 dark:text-rose-300"
                >
                  {bindingKey === 'unbind' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Unlink2 className="h-3.5 w-3.5" />
                  )}
                  <span>解除绑定</span>
                </button>
              </div>
            </div>
          )}

          {/* Search Bar + Refresh */}
          <div className="flex items-center gap-2">
            <div className="flex min-w-0 flex-1 items-center gap-2 rounded-xl border border-[var(--lz-border)] bg-lz-elevated px-3">
              <Search className="h-4 w-4 shrink-0 text-lz-muted" />
              <input
                type="text"
                aria-label="搜索 PC 进程或窗口标题"
                placeholder="搜索进程名或窗口标题..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="h-10 w-full bg-transparent text-xs text-lz-text placeholder:text-lz-muted outline-none"
              />
              {searchQuery && (
                <button
                  type="button"
                  aria-label="清空搜索"
                  onClick={() => setSearchQuery('')}
                  className="text-lz-muted hover:text-lz-text"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>

            <button
              type="button"
              disabled={processesLoading}
              aria-label="刷新进程列表"
              onClick={() => {
                hapticTap(10);
                void fetchProcesses();
              }}
              className="tactile flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-[var(--lz-border)] bg-lz-surface text-lz-secondary shadow-card-subtle disabled:opacity-50"
            >
              <RefreshCw
                className={`h-4 w-4 ${processesLoading ? 'animate-spin text-indigo-600 dark:text-indigo-400' : ''}`}
              />
            </button>
          </div>

          {/* Process List */}
          {processesLoading && processes.length === 0 ? (
            <div className="flex h-36 flex-col items-center justify-center gap-2 text-lz-muted">
              <Loader2 className="h-5 w-5 animate-spin text-indigo-600 dark:text-indigo-400" />
              <span className="text-xs">正在扫描电脑运行中的窗口…</span>
            </div>
          ) : processesError ? (
            <div className="flex h-36 flex-col items-center justify-center gap-2.5 rounded-2xl border border-[var(--lz-border)] bg-lz-elevated p-4 text-center">
              <p className="text-xs text-rose-600 dark:text-rose-400">{processesError}</p>
              <button
                type="button"
                onClick={() => void fetchProcesses()}
                className="tactile rounded-xl border border-[var(--lz-border)] bg-lz-surface px-4 py-1.5 text-xs font-medium text-lz-text"
              >
                重试
              </button>
            </div>
          ) : filteredProcesses.length === 0 ? (
            <div className="flex h-36 flex-col items-center justify-center gap-1.5 rounded-2xl border border-[var(--lz-border)] bg-lz-elevated p-4 text-center">
              <AppWindow className="h-5 w-5 text-lz-muted" />
              <p className="text-xs text-lz-secondary">
                {searchQuery.trim()
                  ? `未找到匹配「${searchQuery.trim()}」的进程或窗口`
                  : '未检测到可控制的桌面窗口'}
              </p>
            </div>
          ) : (
            <div className="space-y-1.5">
              {filteredProcesses.map((proc) => {
                const key = `${proc.pid}-${proc.hwnd}`;
                const isBound =
                  boundProcess !== null &&
                  boundProcess.pid === proc.pid &&
                  (!boundProcess.hwnd || boundProcess.hwnd === proc.hwnd);
                const isBinding = bindingKey === key;

                const catBadgeClass =
                  proc.category === 'player'
                    ? 'bg-indigo-500/15 text-indigo-700 dark:text-indigo-300'
                    : proc.category === 'browser'
                      ? 'bg-sky-500/15 text-sky-700 dark:text-sky-300'
                      : 'bg-slate-200/80 text-slate-600 dark:bg-white/[0.07] dark:text-zinc-400';

                const iconBoxClass =
                  proc.category === 'player'
                    ? 'bg-indigo-500/12 text-indigo-600 dark:bg-indigo-500/20 dark:text-indigo-300'
                    : proc.category === 'browser'
                      ? 'bg-sky-500/12 text-sky-600 dark:bg-sky-500/20 dark:text-sky-300'
                      : 'bg-lz-elevated text-lz-secondary';

                return (
                  <button
                    key={key}
                    type="button"
                    disabled={bindingKey !== null}
                    onClick={() => void handleBindProcess(proc)}
                    className={`tactile flex w-full items-center gap-3 rounded-2xl border p-3 text-left disabled:opacity-60 ${
                      isBound
                        ? 'border-indigo-500/50 bg-indigo-50 dark:border-indigo-400/45 dark:bg-indigo-500/15'
                        : 'border-[var(--lz-border)] bg-lz-surface shadow-card-subtle'
                    }`}
                  >
                    <div
                      className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${iconBoxClass}`}
                    >
                      {isBinding ? (
                        <Loader2 className="h-4 w-4 animate-spin" />
                      ) : (
                        renderCategoryIcon(proc.category)
                      )}
                    </div>

                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="truncate text-sm font-medium text-lz-text">
                          {proc.exeName}
                        </span>
                        <span
                          className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${catBadgeClass}`}
                        >
                          {formatProcessCategory(proc.category)}
                        </span>
                        {proc.hasAudioSession && (
                          <span
                            title="检测到音频会话"
                            aria-label="音频活跃"
                            className="inline-flex items-center gap-0.5 rounded-full bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-300"
                          >
                            <Volume2 className="h-3 w-3" />
                            <span>发声</span>
                          </span>
                        )}
                        <span className="font-mono text-[10px] text-lz-muted">PID {proc.pid}</span>
                      </div>
                      <p className="mt-0.5 truncate text-[11px] text-lz-secondary">
                        {proc.title || proc.exePath || '无窗口标题'}
                      </p>
                    </div>

                    {isBound && (
                      <Check className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-300" />
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}
    </BottomSheet>
  );
}
