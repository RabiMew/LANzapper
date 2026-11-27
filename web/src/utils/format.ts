export function formatTime(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) {
    return '00:00';
  }
  const total = Math.floor(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  if (hours > 0) {
    return `${hours}:${pad(minutes)}:${pad(secs)}`;
  }
  return `${pad(minutes)}:${pad(secs)}`;
}

export function formatCountdown(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) {
    return '00:00';
  }
  const total = Math.ceil(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n: number) => String(n).padStart(2, '0');
  if (hours > 0) {
    return `${hours}:${pad(minutes)}:${pad(secs)}`;
  }
  return `${pad(minutes)}:${pad(secs)}`;
}

export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '0 B';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let val = bytes / 1024;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 100 ? val.toFixed(0) : val.toFixed(val >= 10 ? 1 : 2)} ${units[idx]}`;
}

export function formatDelay(seconds: number): string {
  if (!Number.isFinite(seconds) || Math.abs(seconds) < 0.005) {
    return '0.0s';
  }
  const sign = seconds > 0 ? '+' : '';
  return `${sign}${seconds.toFixed(1)}s`;
}

export function formatSeekDelta(seconds: number): string {
  const rounded = Math.round(seconds);
  if (rounded === 0) return '0s';
  const sign = rounded > 0 ? '+' : '-';
  const abs = Math.abs(rounded);
  if (abs >= 60) {
    const mins = Math.floor(abs / 60);
    const secs = abs % 60;
    return secs > 0 ? `${sign}${mins}m${secs}s` : `${sign}${mins}m`;
  }
  return `${sign}${abs}s`;
}

export function formatAdapterName(adapter: string): string {
  switch (adapter?.toLowerCase()) {
    case 'mpv':
      return 'MPV';
    case 'potplayer':
      return 'PotPlayer';
    case 'vlc':
      return 'VLC';
    case 'keysim':
      return '全局模拟';
    case 'auto':
      return '智能自动';
    default:
      return adapter || '未连接';
  }
}

export function cleanMediaTitle(title: string): string {
  const trimmed = (title || '').trim();
  if (!trimmed) return '等待播放媒体…';
  return trimmed;
}

export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}
