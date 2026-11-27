import { describe, expect, it } from 'vitest';
import {
  clamp,
  cleanMediaTitle,
  formatAdapterName,
  formatCountdown,
  formatDelay,
  formatFileSize,
  formatProcessCategory,
  formatProcessShortName,
  formatSeekDelta,
  formatThemeModeLabel,
  formatTime,
} from './format';

describe('format utilities', () => {
  it('formats playback durations cleanly', () => {
    expect(formatTime(0)).toBe('00:00');
    expect(formatTime(65)).toBe('01:05');
    expect(formatTime(342.9)).toBe('05:42');
    expect(formatTime(3661)).toBe('1:01:01');
    expect(formatTime(-5)).toBe('00:00');
    expect(formatTime(Number.NaN)).toBe('00:00');
  });

  it('formats sleep timer countdowns', () => {
    expect(formatCountdown(0)).toBe('00:00');
    expect(formatCountdown(59.1)).toBe('01:00');
    expect(formatCountdown(1800)).toBe('30:00');
    expect(formatCountdown(3665)).toBe('1:01:05');
  });

  it('formats file sizes with readable units', () => {
    expect(formatFileSize(512)).toBe('512 B');
    expect(formatFileSize(1536)).toBe('1.50 KB');
    expect(formatFileSize(384 * 1024 * 1024)).toBe('384 MB');
    expect(formatFileSize(1.42 * 1024 * 1024 * 1024)).toBe('1.42 GB');
  });

  it('formats subtitle delay and seek deltas', () => {
    expect(formatDelay(0)).toBe('0.0s');
    expect(formatDelay(0.2)).toBe('+0.2s');
    expect(formatDelay(-0.3)).toBe('-0.3s');
    expect(formatSeekDelta(15)).toBe('+15s');
    expect(formatSeekDelta(-10)).toBe('-10s');
    expect(formatSeekDelta(85)).toBe('+1m25s');
    expect(formatSeekDelta(-120)).toBe('-2m');
  });

  it('formats expanded adapter display names, processes, theme labels, and media titles', () => {
    expect(formatAdapterName('auto')).toBe('智能自动');
    expect(formatAdapterName('browser')).toBe('浏览器');
    expect(formatAdapterName('mpv')).toBe('MPV');
    expect(formatAdapterName('potplayer')).toBe('PotPlayer');
    expect(formatAdapterName('mpc')).toBe('MPC');
    expect(formatAdapterName('vlc')).toBe('VLC');
    expect(formatAdapterName('kodi')).toBe('Kodi');
    expect(formatAdapterName('process')).toBe('指定进程');
    expect(formatAdapterName('keysim')).toBe('全局模拟');

    expect(formatProcessCategory('player')).toBe('播放器');
    expect(formatProcessCategory('browser')).toBe('浏览器');
    expect(formatProcessCategory('app')).toBe('窗口');

    expect(
      formatProcessShortName({
        pid: 1024,
        hwnd: 99,
        exeName: 'chrome.exe',
        exePath: 'C:\\chrome.exe',
        title: 'Bilibili',
        category: 'browser',
        profile: 'chromium',
        recommended: true,
        hasAudioSession: true,
      }),
    ).toBe('chrome.exe');
    expect(formatProcessShortName(null)).toBe('指定进程');

    expect(formatThemeModeLabel('system')).toBe('跟随系统');
    expect(formatThemeModeLabel('light')).toBe('亮色');
    expect(formatThemeModeLabel('dark')).toBe('暗色');

    expect(cleanMediaTitle('')).toBe('等待播放媒体…');
    expect(cleanMediaTitle('  芙莉莲 - 01.mkv  ')).toBe('芙莉莲 - 01.mkv');
    expect(clamp(150, 0, 100)).toBe(100);
    expect(clamp(-5, 0, 100)).toBe(0);
  });
});
