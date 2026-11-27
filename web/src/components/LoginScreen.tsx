import { useState, type FormEvent } from 'react';
import { Delete, KeyRound, Lock, Zap } from 'lucide-react';
import { hapticTap } from '../utils/haptics';

interface LoginScreenProps {
  error: string | null;
  onVerify: (credentials: { pin?: string; token?: string }) => Promise<boolean>;
}

const KEYPAD_KEYS = ['1', '2', '3', '4', '5', '6', '7', '8', '9'];

export function LoginScreen({ error, onVerify }: LoginScreenProps) {
  const [mode, setMode] = useState<'pin' | 'token'>('pin');
  const [pin, setPin] = useState('');
  const [tokenInput, setTokenInput] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const handleDigit = async (digit: string) => {
    if (submitting || pin.length >= 4) return;
    hapticTap(12);
    const next = pin + digit;
    setPin(next);
    if (next.length === 4) {
      setSubmitting(true);
      const ok = await onVerify({ pin: next });
      setSubmitting(false);
      if (!ok) {
        setPin('');
      }
    }
  };

  const handleBackspace = () => {
    if (submitting || pin.length === 0) return;
    hapticTap(10);
    setPin((prev) => prev.slice(0, -1));
  };

  const handleClear = () => {
    if (submitting) return;
    hapticTap(10);
    setPin('');
  };

  const handleTokenSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const cleaned = tokenInput.trim();
    if (!cleaned || submitting) return;
    hapticTap(15);
    setSubmitting(true);
    await onVerify({ token: cleaned });
    setSubmitting(false);
  };

  return (
    <div className="flex h-[100dvh] w-full flex-col items-center justify-between bg-black px-6 py-8 safe-top safe-bottom">
      <div className="flex flex-col items-center pt-4 text-center">
        <div className="mb-4 flex h-16 w-16 items-center justify-center rounded-2xl border border-indigo-400/25 bg-indigo-500/10 shadow-violet-glow">
          <Zap className="h-8 w-8 text-indigo-400" />
        </div>
        <h1 className="text-xl font-semibold tracking-tight text-zinc-100">LANzapper</h1>
        <p className="mt-1 text-xs text-zinc-400">
          {mode === 'pin' ? '输入电脑端显示的 4 位配对 PIN 码' : '输入电脑端生成的连接 Token'}
        </p>
      </div>

      <div className="w-full max-w-xs">
        {mode === 'pin' ? (
          <>
            <div
              className="mb-5 flex items-center justify-center gap-4"
              aria-label="PIN 输入指示"
            >
              {[0, 1, 2, 3].map((idx) => {
                const filled = idx < pin.length;
                return (
                  <div
                    key={idx}
                    className={`flex h-14 w-12 items-center justify-center rounded-2xl border text-xl font-semibold transition-all ${
                      filled
                        ? 'border-indigo-400/60 bg-indigo-500/15 text-indigo-200 shadow-violet-glow'
                        : 'border-white/10 bg-[#121212] text-zinc-600'
                    }`}
                  >
                    {filled ? '•' : ''}
                  </div>
                );
              })}
            </div>

            {error && (
              <p role="alert" className="mb-4 text-center text-xs text-rose-400">
                {error}
              </p>
            )}

            <div className="grid grid-cols-3 gap-3">
              {KEYPAD_KEYS.map((digit) => (
                <button
                  key={digit}
                  type="button"
                  disabled={submitting}
                  onClick={() => void handleDigit(digit)}
                  className="tactile flex h-14 items-center justify-center rounded-2xl border border-white/[0.08] bg-[#121212] text-xl font-medium text-zinc-100 active:bg-[#1E1E24] disabled:opacity-50"
                >
                  {digit}
                </button>
              ))}
              <button
                type="button"
                disabled={submitting}
                onClick={handleClear}
                className="tactile flex h-14 items-center justify-center rounded-2xl border border-white/[0.06] bg-[#0B0B0D] text-xs font-medium text-zinc-400 active:bg-[#18181B]"
              >
                清空
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={() => void handleDigit('0')}
                className="tactile flex h-14 items-center justify-center rounded-2xl border border-white/[0.08] bg-[#121212] text-xl font-medium text-zinc-100 active:bg-[#1E1E24] disabled:opacity-50"
              >
                0
              </button>
              <button
                type="button"
                disabled={submitting}
                onClick={handleBackspace}
                aria-label="退格"
                className="tactile flex h-14 items-center justify-center rounded-2xl border border-white/[0.06] bg-[#0B0B0D] text-zinc-300 active:bg-[#18181B]"
              >
                <Delete className="h-5 w-5" />
              </button>
            </div>
          </>
        ) : (
          <form onSubmit={handleTokenSubmit} className="space-y-4">
            <div className="rounded-2xl border border-white/10 bg-[#121212] p-3">
              <label htmlFor="token-input" className="mb-1.5 block text-xs text-zinc-400">
                访问 Token
              </label>
              <input
                id="token-input"
                type="text"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                placeholder="例如 k9x2m7"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                className="w-full rounded-xl border border-white/10 bg-black px-3.5 py-3 text-sm text-zinc-100 outline-none focus:border-indigo-400/60"
              />
            </div>

            {error && (
              <p role="alert" className="text-center text-xs text-rose-400">
                {error}
              </p>
            )}

            <button
              type="submit"
              disabled={submitting || !tokenInput.trim()}
              className="tactile flex h-12 w-full items-center justify-center gap-2 rounded-2xl bg-indigo-500/90 text-sm font-medium text-white shadow-violet-glow disabled:opacity-40"
            >
              <KeyRound className="h-4 w-4" />
              <span>{submitting ? '正在验证…' : '验证并连接'}</span>
            </button>
          </form>
        )}
      </div>

      <div className="pb-2">
        <button
          type="button"
          onClick={() => {
            hapticTap(10);
            setMode((prev) => (prev === 'pin' ? 'token' : 'pin'));
          }}
          className="tactile inline-flex items-center gap-1.5 rounded-full border border-white/[0.08] bg-[#121212] px-4 py-2 text-xs text-zinc-300"
        >
          {mode === 'pin' ? (
            <>
              <KeyRound className="h-3.5 w-3.5 text-indigo-400" />
              <span>改用 Token 登录</span>
            </>
          ) : (
            <>
              <Lock className="h-3.5 w-3.5 text-indigo-400" />
              <span>改用 4 位 PIN 码</span>
            </>
          )}
        </button>
      </div>
    </div>
  );
}
