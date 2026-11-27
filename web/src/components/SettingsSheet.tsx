import { useEffect, useState } from 'react';
import {
  Check,
  Copy,
  Lightbulb,
  LogOut,
  Minus,
  Monitor,
  Moon,
  Network,
  Plus,
  QrCode,
  Sun,
  Wifi,
} from 'lucide-react';
import { getInterfaces, getQrJson, selectInterface } from '../services/api';
import type {
  AdapterMode,
  NetworkInterface,
  ProcessInfo,
  QrResponse,
  ResolvedTheme,
  ThemeMode,
} from '../types/protocol';
import { formatAdapterName, formatProcessShortName } from '../utils/format';
import { hapticTap } from '../utils/haptics';
import { BottomSheet } from './BottomSheet';

interface SettingsSheetProps {
  open: boolean;
  token: string | null;
  skipOpSeconds: number;
  touchpadSensitivity: number;
  adapterMode: AdapterMode;
  activeAdapter: string;
  targetProcess?: ProcessInfo | null;
  themeMode: ThemeMode;
  resolvedTheme: ResolvedTheme;
  wakeLockSupported: boolean;
  wakeLockActive: boolean;
  requireAuth: boolean;
  onClose: () => void;
  onUpdateSkipOp: (seconds: number) => Promise<void>;
  onSensitivityChange: (value: number) => void;
  onThemeModeChange: (mode: ThemeMode) => void;
  onOpenAdapterSheet: () => void;
  onToggleWakeLock: () => void;
  onLogout: () => void;
  onNotify: (msg: string, tone?: 'info' | 'success' | 'error') => void;
}

const SKIP_OP_PRESETS = [60, 85, 90, 120];

const THEME_OPTIONS: Array<{
  mode: ThemeMode;
  label: string;
  icon: typeof Monitor;
}> = [
  { mode: 'system', label: '跟随系统', icon: Monitor },
  { mode: 'light', label: '亮色', icon: Sun },
  { mode: 'dark', label: '暗色', icon: Moon },
];

export function SettingsSheet({
  open,
  token,
  skipOpSeconds,
  touchpadSensitivity,
  adapterMode,
  activeAdapter,
  targetProcess = null,
  themeMode,
  resolvedTheme,
  wakeLockSupported,
  wakeLockActive,
  requireAuth,
  onClose,
  onUpdateSkipOp,
  onSensitivityChange,
  onThemeModeChange,
  onOpenAdapterSheet,
  onToggleWakeLock,
  onLogout,
  onNotify,
}: SettingsSheetProps) {
  const [interfaces, setInterfaces] = useState<NetworkInterface[]>([]);
  const [selectedIp, setSelectedIp] = useState<string>('');
  const [qr, setQr] = useState<QrResponse | null>(null);
  const [copied, setCopied] = useState(false);

  const loadNetworkAndQr = async () => {
    try {
      const [ifacesRes, qrRes] = await Promise.all([
        getInterfaces(token),
        getQrJson(token),
      ]);
      setInterfaces(ifacesRes.interfaces);
      setSelectedIp(ifacesRes.selectedIp || qrRes.ip);
      setQr(qrRes);
    } catch {
      // Ignore transient errors while sheet opens
    }
  };

  useEffect(() => {
    if (!open) return;
    void loadNetworkAndQr();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, token]);

  const handleSelectInterface = async (ip: string) => {
    hapticTap(14);
    try {
      await selectInterface(token, ip);
      setSelectedIp(ip);
      const updatedQr = await getQrJson(token);
      setQr(updatedQr);
      onNotify(`连接网卡已切换至 ${ip}`, 'success');
    } catch {
      onNotify('切换网卡失败', 'error');
    }
  };

  const handleCopyUrl = async () => {
    if (!qr?.url) return;
    hapticTap(12);
    try {
      await navigator.clipboard.writeText(qr.url);
      setCopied(true);
      onNotify('连接地址已复制', 'success');
      setTimeout(() => setCopied(false), 1800);
    } catch {
      onNotify('复制失败，请手动长按复制', 'error');
    }
  };

  const modeSummary =
    activeAdapter === 'process' && targetProcess
      ? `指定进程 · ${formatProcessShortName(targetProcess)}`
      : `${formatAdapterName(adapterMode)} · ${formatAdapterName(activeAdapter)}`;

  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="设置与连接"
      subtitle="外观主题、遥控偏好、网卡切换与连接二维码"
    >
      <div className="space-y-4 pb-2">
        {/* Theme Selector (System / Light / Dark) */}
        <div className="rounded-2xl border border-[var(--lz-border)] bg-lz-surface p-3.5 shadow-card-subtle">
          <div className="mb-2.5 flex items-center justify-between">
            <span className="text-xs font-medium text-lz-text">外观主题</span>
            <span className="rounded-md bg-lz-elevated px-2 py-0.5 text-[11px] font-medium text-lz-secondary">
              当前：{resolvedTheme === 'dark' ? '暗色' : '亮色'}
            </span>
          </div>
          <div
            role="radiogroup"
            aria-label="外观主题选择"
            className="grid grid-cols-3 gap-1.5 rounded-xl bg-lz-elevated p-1"
          >
            {THEME_OPTIONS.map(({ mode, label, icon: Icon }) => {
              const selected = themeMode === mode;
              return (
                <button
                  key={mode}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  onClick={() => {
                    hapticTap(10);
                    onThemeModeChange(mode);
                  }}
                  className={`tactile flex h-9 items-center justify-center gap-1.5 rounded-lg text-xs font-medium ${
                    selected
                      ? 'bg-lz-surface text-indigo-600 shadow-card-subtle dark:text-indigo-300'
                      : 'text-lz-secondary hover:text-lz-text'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                  <span>{label}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Skip OP Duration */}
        <div className="rounded-2xl border border-[var(--lz-border)] bg-lz-surface p-3.5 shadow-card-subtle">
          <div className="mb-2.5 flex items-center justify-between">
            <span className="text-xs font-medium text-lz-text">一键跳过 OP 时长</span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                aria-label="减少 5 秒"
                onClick={() => {
                  hapticTap(10);
                  void onUpdateSkipOp(skipOpSeconds - 5);
                }}
                className="tactile flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--lz-border)] bg-lz-elevated text-lz-text"
              >
                <Minus className="h-3.5 w-3.5" />
              </button>
              <span className="w-12 text-center text-sm font-semibold tabular-nums text-indigo-600 dark:text-indigo-300">
                {skipOpSeconds}s
              </span>
              <button
                type="button"
                aria-label="增加 5 秒"
                onClick={() => {
                  hapticTap(10);
                  void onUpdateSkipOp(skipOpSeconds + 5);
                }}
                className="tactile flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--lz-border)] bg-lz-elevated text-lz-text"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <div className="grid grid-cols-4 gap-1.5">
            {SKIP_OP_PRESETS.map((sec) => (
              <button
                key={sec}
                type="button"
                onClick={() => {
                  hapticTap(10);
                  void onUpdateSkipOp(sec);
                }}
                className={`tactile h-8 rounded-xl border text-xs font-medium tabular-nums ${
                  skipOpSeconds === sec
                    ? 'border-indigo-500/45 bg-indigo-50 text-indigo-700 dark:border-indigo-400/45 dark:bg-indigo-500/20 dark:text-indigo-200'
                    : 'border-[var(--lz-border)] bg-lz-elevated text-lz-secondary'
                }`}
              >
                {sec}s
              </button>
            ))}
          </div>
        </div>

        {/* Touchpad Sensitivity */}
        <div className="rounded-2xl border border-[var(--lz-border)] bg-lz-surface p-3.5 shadow-card-subtle">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-medium text-lz-text">触控板灵敏度</span>
            <span className="text-xs font-semibold tabular-nums text-indigo-600 dark:text-indigo-300">
              {touchpadSensitivity.toFixed(1)}x
            </span>
          </div>
          <input
            type="range"
            aria-label="设置中的触控板灵敏度"
            min={0.5}
            max={3.0}
            step={0.1}
            value={touchpadSensitivity}
            onChange={(e) => onSensitivityChange(Number(e.target.value))}
            className="oled-slider w-full"
          />
        </div>

        {/* Adapter Mode & Wake Lock */}
        <div className="grid grid-cols-2 gap-2.5">
          <button
            type="button"
            onClick={() => {
              hapticTap(12);
              onClose();
              onOpenAdapterSheet();
            }}
            className="tactile flex flex-col items-start rounded-2xl border border-[var(--lz-border)] bg-lz-surface p-3 text-left shadow-card-subtle"
          >
            <span className="text-[11px] text-lz-secondary">控制模式 / 进程</span>
            <span className="mt-1 w-full truncate text-xs font-semibold text-lz-text">
              {modeSummary}
            </span>
          </button>

          <button
            type="button"
            disabled={!wakeLockSupported}
            onClick={() => {
              hapticTap(12);
              onToggleWakeLock();
            }}
            className={`tactile flex flex-col items-start rounded-2xl border p-3 text-left disabled:opacity-45 ${
              wakeLockActive
                ? 'border-indigo-500/45 bg-indigo-50 dark:border-indigo-400/40 dark:bg-indigo-500/15'
                : 'border-[var(--lz-border)] bg-lz-surface shadow-card-subtle'
            }`}
          >
            <span className="flex items-center gap-1 text-[11px] text-lz-secondary">
              <Lightbulb className="h-3 w-3" />
              <span>屏幕常亮</span>
            </span>
            <span className="mt-1 text-xs font-semibold text-lz-text">
              {!wakeLockSupported ? '浏览器不支持' : wakeLockActive ? '已开启' : '未开启'}
            </span>
          </button>
        </div>

        {/* Network Interface Switcher */}
        {interfaces.length > 0 && (
          <div className="rounded-2xl border border-[var(--lz-border)] bg-lz-surface p-3.5 shadow-card-subtle">
            <div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-lz-text">
              <Network className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
              <span>PC 局域网网卡切换</span>
            </div>
            <div className="space-y-1.5">
              {interfaces.map((iface) => {
                const isSelected = iface.ip === selectedIp;
                return (
                  <button
                    key={`${iface.name}-${iface.ip}`}
                    type="button"
                    onClick={() => void handleSelectInterface(iface.ip)}
                    className={`tactile flex w-full items-center justify-between gap-2 rounded-xl border px-3 py-2 text-left ${
                      isSelected
                        ? 'border-indigo-500/45 bg-indigo-50 dark:border-indigo-400/45 dark:bg-indigo-500/15'
                        : 'border-[var(--lz-border)] bg-lz-elevated'
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <Wifi className="h-3.5 w-3.5 shrink-0 text-lz-secondary" />
                        <span className="text-xs font-semibold tabular-nums text-lz-text">
                          {iface.ip}
                        </span>
                        {iface.recommended && (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-700 dark:text-emerald-300">
                            推荐
                          </span>
                        )}
                        {iface.isVirtual && (
                          <span className="rounded bg-slate-200/80 px-1.5 py-0.5 text-[10px] text-slate-600 dark:bg-white/[0.07] dark:text-zinc-500">
                            虚拟网卡
                          </span>
                        )}
                      </div>
                      <p className="truncate text-[10px] text-lz-muted">{iface.name}</p>
                    </div>
                    {isSelected && (
                      <Check className="h-4 w-4 shrink-0 text-indigo-600 dark:text-indigo-300" />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* QR Code Preview */}
        {qr && (
          <div className="rounded-2xl border border-[var(--lz-border)] bg-lz-surface p-3.5 shadow-card-subtle">
            <div className="mb-3 flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-medium text-lz-text">
                <QrCode className="h-3.5 w-3.5 text-indigo-600 dark:text-indigo-400" />
                <span>扫码连接 / 分享遥控</span>
              </span>
              {qr.pin && (
                <span className="rounded-lg border border-indigo-500/30 bg-indigo-50 px-2 py-0.5 text-xs font-semibold tabular-nums text-indigo-700 dark:border-indigo-400/30 dark:bg-indigo-500/15 dark:text-indigo-200">
                  PIN: {qr.pin}
                </span>
              )}
            </div>

            {qr.dataUrl && (
              <div className="mx-auto mb-3 flex w-44 items-center justify-center rounded-2xl border border-slate-200 bg-white p-2.5 dark:border-transparent">
                <img src={qr.dataUrl} alt="LANzapper 连接二维码" className="h-36 w-36" />
              </div>
            )}

            <div className="flex items-center gap-2 rounded-xl border border-[var(--lz-border)] bg-lz-elevated px-3 py-2 dark:bg-black">
              <span className="min-w-0 flex-1 truncate text-[11px] text-lz-secondary">
                {qr.url}
              </span>
              <button
                type="button"
                onClick={() => void handleCopyUrl()}
                className="tactile flex shrink-0 items-center gap-1 rounded-lg border border-[var(--lz-border)] bg-lz-surface px-2.5 py-1 text-[11px] font-medium text-lz-text dark:bg-[#18181B]"
              >
                {copied ? (
                  <>
                    <Check className="h-3 w-3 text-emerald-600 dark:text-emerald-400" />
                    <span>已复制</span>
                  </>
                ) : (
                  <>
                    <Copy className="h-3 w-3" />
                    <span>复制</span>
                  </>
                )}
              </button>
            </div>
          </div>
        )}

        {/* Logout / Switch PIN */}
        {requireAuth && (
          <button
            type="button"
            onClick={() => {
              hapticTap(15);
              onClose();
              onLogout();
            }}
            className="tactile flex h-12 w-full items-center justify-center gap-2 rounded-2xl border border-rose-500/30 bg-rose-500/10 text-sm font-medium text-rose-700 dark:border-rose-400/25 dark:text-rose-300"
          >
            <LogOut className="h-4 w-4" />
            <span>退出当前令牌 / 切换 PIN</span>
          </button>
        )}
      </div>
    </BottomSheet>
  );
}
