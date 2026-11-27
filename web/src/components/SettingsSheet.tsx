import { useEffect, useState } from 'react';
import {
  Check,
  Copy,
  LogOut,
  Minus,
  Network,
  Plus,
  QrCode,
  Sun,
  Wifi,
} from 'lucide-react';
import { getInterfaces, getQrJson, selectInterface } from '../services/api';
import type { AdapterMode, NetworkInterface, QrResponse } from '../types/protocol';
import { formatAdapterName } from '../utils/format';
import { hapticTap } from '../utils/haptics';
import { BottomSheet } from './BottomSheet';

interface SettingsSheetProps {
  open: boolean;
  token: string | null;
  skipOpSeconds: number;
  touchpadSensitivity: number;
  adapterMode: AdapterMode;
  activeAdapter: string;
  wakeLockSupported: boolean;
  wakeLockActive: boolean;
  requireAuth: boolean;
  onClose: () => void;
  onUpdateSkipOp: (seconds: number) => Promise<void>;
  onSensitivityChange: (value: number) => void;
  onOpenAdapterSheet: () => void;
  onToggleWakeLock: () => void;
  onLogout: () => void;
  onNotify: (msg: string, tone?: 'info' | 'success' | 'error') => void;
}

const SKIP_OP_PRESETS = [60, 85, 90, 120];

export function SettingsSheet({
  open,
  token,
  skipOpSeconds,
  touchpadSensitivity,
  adapterMode,
  activeAdapter,
  wakeLockSupported,
  wakeLockActive,
  requireAuth,
  onClose,
  onUpdateSkipOp,
  onSensitivityChange,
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

  return (
    <BottomSheet
      open={open}
      onClose={onClose}
      title="设置与连接"
      subtitle="偏好设置、网卡切换与共享连接二维码"
    >
      <div className="space-y-4 pb-2">
        {/* Skip OP Duration */}
        <div className="rounded-2xl border border-white/[0.08] bg-[#121212] p-3.5">
          <div className="mb-2.5 flex items-center justify-between">
            <span className="text-xs font-medium text-zinc-200">一键跳过 OP 时长</span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                aria-label="减少 5 秒"
                onClick={() => {
                  hapticTap(10);
                  void onUpdateSkipOp(skipOpSeconds - 5);
                }}
                className="tactile flex h-7 w-7 items-center justify-center rounded-lg border border-white/10 bg-[#18181B] text-zinc-300"
              >
                <Minus className="h-3.5 w-3.5" />
              </button>
              <span className="w-12 text-center text-sm font-semibold tabular-nums text-indigo-300">
                {skipOpSeconds}s
              </span>
              <button
                type="button"
                aria-label="增加 5 秒"
                onClick={() => {
                  hapticTap(10);
                  void onUpdateSkipOp(skipOpSeconds + 5);
                }}
                className="tactile flex h-7 w-7 items-center justify-center rounded-lg border border-white/10 bg-[#18181B] text-zinc-300"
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
                    ? 'border-indigo-400/45 bg-indigo-500/20 text-indigo-200'
                    : 'border-white/[0.06] bg-[#18181B] text-zinc-400'
                }`}
              >
                {sec}s
              </button>
            ))}
          </div>
        </div>

        {/* Touchpad Sensitivity */}
        <div className="rounded-2xl border border-white/[0.08] bg-[#121212] p-3.5">
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-medium text-zinc-200">触控板灵敏度</span>
            <span className="text-xs font-semibold tabular-nums text-indigo-300">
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
            className="tactile flex flex-col items-start rounded-2xl border border-white/[0.08] bg-[#121212] p-3 text-left"
          >
            <span className="text-[11px] text-zinc-400">播放器模式</span>
            <span className="mt-1 text-xs font-semibold text-zinc-100">
              {formatAdapterName(adapterMode)} · {formatAdapterName(activeAdapter)}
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
                ? 'border-indigo-400/40 bg-indigo-500/15'
                : 'border-white/[0.08] bg-[#121212]'
            }`}
          >
            <span className="flex items-center gap-1 text-[11px] text-zinc-400">
              <Sun className="h-3 w-3" />
              <span>屏幕常亮</span>
            </span>
            <span className="mt-1 text-xs font-semibold text-zinc-100">
              {!wakeLockSupported ? '浏览器不支持' : wakeLockActive ? '已开启' : '未开启'}
            </span>
          </button>
        </div>

        {/* Network Interface Switcher */}
        {interfaces.length > 0 && (
          <div className="rounded-2xl border border-white/[0.08] bg-[#121212] p-3.5">
            <div className="mb-2 flex items-center gap-1.5 text-xs font-medium text-zinc-200">
              <Network className="h-3.5 w-3.5 text-indigo-400" />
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
                        ? 'border-indigo-400/45 bg-indigo-500/15'
                        : 'border-white/[0.06] bg-[#18181B]'
                    }`}
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <Wifi className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
                        <span className="text-xs font-semibold tabular-nums text-zinc-100">
                          {iface.ip}
                        </span>
                        {iface.recommended && (
                          <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] text-emerald-300">
                            推荐
                          </span>
                        )}
                        {iface.isVirtual && (
                          <span className="rounded bg-white/[0.07] px-1.5 py-0.5 text-[10px] text-zinc-500">
                            虚拟网卡
                          </span>
                        )}
                      </div>
                      <p className="truncate text-[10px] text-zinc-500">{iface.name}</p>
                    </div>
                    {isSelected && <Check className="h-4 w-4 shrink-0 text-indigo-300" />}
                  </button>
                );
              })}
            </div>
          </div>
        )}

        {/* QR Code Preview */}
        {qr && (
          <div className="rounded-2xl border border-white/[0.08] bg-[#121212] p-3.5">
            <div className="mb-3 flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-medium text-zinc-200">
                <QrCode className="h-3.5 w-3.5 text-indigo-400" />
                <span>扫码连接 / 分享遥控</span>
              </span>
              {qr.pin && (
                <span className="rounded-lg border border-indigo-400/30 bg-indigo-500/15 px-2 py-0.5 text-xs font-semibold tabular-nums text-indigo-200">
                  PIN: {qr.pin}
                </span>
              )}
            </div>

            {qr.dataUrl && (
              <div className="mx-auto mb-3 flex w-44 items-center justify-center rounded-2xl bg-white p-2.5">
                <img src={qr.dataUrl} alt="LANzapper 连接二维码" className="h-36 w-36" />
              </div>
            )}

            <div className="flex items-center gap-2 rounded-xl border border-white/[0.06] bg-black px-3 py-2">
              <span className="min-w-0 flex-1 truncate text-[11px] text-zinc-400">
                {qr.url}
              </span>
              <button
                type="button"
                onClick={() => void handleCopyUrl()}
                className="tactile flex shrink-0 items-center gap-1 rounded-lg bg-[#18181B] px-2.5 py-1 text-[11px] font-medium text-zinc-200"
              >
                {copied ? (
                  <>
                    <Check className="h-3 w-3 text-emerald-400" />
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
            className="tactile flex h-12 w-full items-center justify-center gap-2 rounded-2xl border border-rose-400/25 bg-rose-500/10 text-sm font-medium text-rose-300"
          >
            <LogOut className="h-4 w-4" />
            <span>退出当前令牌 / 切换 PIN</span>
          </button>
        )}
      </div>
    </BottomSheet>
  );
}
