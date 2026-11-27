import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { LoginScreen } from './LoginScreen';
import { RemoteTab } from './RemoteTab';
import { SleepTimerSheet } from './SleepTimerSheet';
import { TouchpadTab } from './TouchpadTab';
import { DEFAULT_PLAYER_STATE, type PlayerState } from '../types/protocol';

const mpvState: PlayerState = {
  ...DEFAULT_PLAYER_STATE,
  adapter: 'mpv',
  adapterMode: 'auto',
  connected: true,
  title: '[SubsPlease] 葬送的芙莉莲 - 01 [1080p].mkv',
  paused: false,
  position: 342,
  duration: 1440,
  volume: 65,
  muted: false,
  fullscreen: false,
  speed: 1.0,
  subDelay: 0,
  subtitles: [{ id: 1, title: '简体中文', lang: 'zh', selected: true }],
  audioTracks: [{ id: 1, title: 'Japanese (FLAC)', lang: 'ja', selected: true }],
  capabilities: {
    bidirectional: true,
    seekAbsolute: true,
    tracks: true,
    screenshot: true,
    speed: true,
    playlist: true,
  },
};

describe('LoginScreen', () => {
  it('auto-submits 4-digit PIN and supports switching to Token login', async () => {
    const onVerify = vi.fn().mockResolvedValue(true);
    render(<LoginScreen error={null} onVerify={onVerify} />);

    fireEvent.click(screen.getByRole('button', { name: '1' }));
    fireEvent.click(screen.getByRole('button', { name: '2' }));
    fireEvent.click(screen.getByRole('button', { name: '3' }));
    fireEvent.click(screen.getByRole('button', { name: '4' }));

    await waitFor(() => {
      expect(onVerify).toHaveBeenCalledWith({ pin: '1234' });
    });

    fireEvent.click(screen.getByRole('button', { name: /改用 Token 登录/ }));
    const input = screen.getByLabelText('访问 Token');
    fireEvent.change(input, { target: { value: 'k9x2m7' } });
    fireEvent.click(screen.getByRole('button', { name: /验证并连接/ }));

    await waitFor(() => {
      expect(onVerify).toHaveBeenCalledWith({ token: 'k9x2m7' });
    });
  });
});

describe('RemoteTab', () => {
  it('renders bidirectional progress bar and sends playback, skip OP, and quick commands', () => {
    const onSendCommand = vi.fn().mockResolvedValue({ ok: true });
    const onSendFireAndForget = vi.fn();
    const onCaptureScreenshot = vi.fn();
    const onOpenSubtitles = vi.fn();
    const onOpenAudio = vi.fn();
    const onOpenSpeed = vi.fn();

    render(
      <RemoteTab
        playerState={mpvState}
        displayPosition={342}
        setDisplayPosition={vi.fn()}
        skipOpSeconds={85}
        screenshotLoading={false}
        onSendCommand={onSendCommand}
        onSendFireAndForget={onSendFireAndForget}
        onCaptureScreenshot={onCaptureScreenshot}
        onOpenSubtitles={onOpenSubtitles}
        onOpenAudio={onOpenAudio}
        onOpenSpeed={onOpenSpeed}
      />,
    );

    expect(screen.getByText('05:42')).toBeInTheDocument();
    expect(screen.getByText('24:00')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '暂停' }));
    expect(onSendCommand).toHaveBeenCalledWith('play_pause');

    fireEvent.click(screen.getByRole('button', { name: /跳过 OP/ }));
    expect(onSendCommand).toHaveBeenCalledWith('seek', { mode: 'relative', value: 85 });

    fireEvent.click(screen.getByRole('button', { name: '快退 10 秒' }));
    expect(onSendCommand).toHaveBeenCalledWith('seek', { mode: 'relative', value: -10 });

    fireEvent.click(screen.getByRole('button', { name: '快进 10 秒' }));
    expect(onSendCommand).toHaveBeenCalledWith('seek', { mode: 'relative', value: 10 });

    fireEvent.click(screen.getByRole('button', { name: '下一集' }));
    expect(onSendCommand).toHaveBeenCalledWith('next_episode');

    fireEvent.click(screen.getByRole('button', { name: /字幕/ }));
    expect(onOpenSubtitles).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /截图/ }));
    expect(onCaptureScreenshot).toHaveBeenCalledTimes(1);
  });

  it('shows Global Hotkey hint when capabilities.bidirectional is false', () => {
    render(
      <RemoteTab
        playerState={DEFAULT_PLAYER_STATE}
        displayPosition={0}
        setDisplayPosition={vi.fn()}
        skipOpSeconds={90}
        screenshotLoading={false}
        onSendCommand={vi.fn().mockResolvedValue({ ok: true })}
        onSendFireAndForget={vi.fn()}
        onCaptureScreenshot={vi.fn()}
        onOpenSubtitles={vi.fn()}
        onOpenAudio={vi.fn()}
        onOpenSpeed={vi.fn()}
      />,
    );

    expect(screen.getByText('全局快捷键模式')).toBeInTheDocument();
    expect(screen.getByText('+90s')).toBeInTheDocument();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('triggers 2.0x speed hold on long-press and restores original speed on release', () => {
    vi.useFakeTimers();
    const onSendCommand = vi.fn().mockResolvedValue({ ok: true });

    render(
      <RemoteTab
        playerState={{ ...mpvState, speed: 1.25 }}
        displayPosition={100}
        setDisplayPosition={vi.fn()}
        skipOpSeconds={85}
        screenshotLoading={false}
        onSendCommand={onSendCommand}
        onSendFireAndForget={vi.fn()}
        onCaptureScreenshot={vi.fn()}
        onOpenSubtitles={vi.fn()}
        onOpenAudio={vi.fn()}
        onOpenSpeed={vi.fn()}
      />,
    );

    const pad = screen.getByRole('region', { name: '盲操手势区' });
    fireEvent.pointerDown(pad, { pointerId: 1, clientX: 100, clientY: 80 });
    act(() => {
      vi.advanceTimersByTime(360);
    });

    expect(onSendCommand).toHaveBeenCalledWith('set_speed', { value: 2.0 }, { silent: true });

    fireEvent.pointerUp(pad, { pointerId: 1, clientX: 100, clientY: 80 });
    expect(onSendCommand).toHaveBeenCalledWith('set_speed', { value: 1.25 }, { silent: true });
  });
});

describe('TouchpadTab', () => {
  it('sends text input and PC shortcut keys including modifier combos', async () => {
    const onSendCommand = vi.fn().mockResolvedValue({ ok: true });
    const onSendFireAndForget = vi.fn();

    render(
      <TouchpadTab
        sensitivity={1.5}
        onSensitivityChange={vi.fn()}
        onSendCommand={onSendCommand}
        onSendFireAndForget={onSendFireAndForget}
      />,
    );

    const input = screen.getByLabelText('输入文字发送到电脑');
    fireEvent.change(input, { target: { value: '葬送的芙莉莲' } });
    fireEvent.click(screen.getByRole('button', { name: '发送' }));

    await waitFor(() => {
      expect(onSendCommand).toHaveBeenCalledWith('send_text', { text: '葬送的芙莉莲' });
    });

    fireEvent.click(screen.getByRole('button', { name: 'Alt+Tab' }));
    expect(onSendCommand).toHaveBeenCalledWith('send_key', {
      key: 'Tab',
      modifiers: ['Alt'],
    });

    fireEvent.click(screen.getByRole('button', { name: '右键菜单' }));
    expect(onSendFireAndForget).toHaveBeenCalledWith('mouse_click', { button: 'right' });
  });
});

describe('SleepTimerSheet', () => {
  it('configures countdown with selected power action and supports after_episode', async () => {
    const onConfigure = vi.fn().mockResolvedValue({ ok: true });
    const onClose = vi.fn();

    render(
      <SleepTimerSheet
        open={true}
        sleepTimer={DEFAULT_PLAYER_STATE.sleepTimer}
        onClose={onClose}
        onConfigure={onConfigure}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '关屏' }));
    fireEvent.click(screen.getByRole('button', { name: '30 分钟' }));

    await waitFor(() => {
      expect(onConfigure).toHaveBeenCalledWith('countdown', 30, 'screen_off');
      expect(onClose).toHaveBeenCalled();
    });
  });
});
