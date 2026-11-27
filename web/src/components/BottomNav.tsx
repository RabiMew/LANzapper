import { FolderOpen, Gamepad2, MousePointer2 } from 'lucide-react';
import type { ActiveTab } from '../types/protocol';
import { hapticTap } from '../utils/haptics';

interface BottomNavProps {
  activeTab: ActiveTab;
  onChange: (tab: ActiveTab) => void;
}

const TABS: Array<{ id: ActiveTab; label: string; icon: typeof Gamepad2 }> = [
  { id: 'remote', label: '遥控', icon: Gamepad2 },
  { id: 'touchpad', label: '触控板', icon: MousePointer2 },
  { id: 'episodes', label: '选集', icon: FolderOpen },
];

export function BottomNav({ activeTab, onChange }: BottomNavProps) {
  return (
    <nav
      aria-label="主导航"
      className="shrink-0 border-t border-white/[0.08] bg-black/95 px-4 pt-1.5 safe-bottom"
    >
      <div className="mx-auto grid max-w-md grid-cols-3 gap-2">
        {TABS.map(({ id, label, icon: Icon }) => {
          const active = activeTab === id;
          return (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={active}
              onClick={() => {
                if (activeTab !== id) {
                  hapticTap(10);
                  onChange(id);
                }
              }}
              className={`tactile flex min-h-[48px] flex-col items-center justify-center gap-0.5 rounded-2xl py-1.5 ${
                active
                  ? 'bg-indigo-500/15 text-indigo-300'
                  : 'text-zinc-500 hover:text-zinc-300'
              }`}
            >
              <Icon className="h-5 w-5" />
              <span className="text-[11px] font-medium">{label}</span>
            </button>
          );
        })}
      </div>
    </nav>
  );
}
