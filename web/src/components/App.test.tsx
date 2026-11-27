import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AdapterSheet } from './AdapterSheet';
import { LoginScreen } from './LoginScreen';
import { RemoteTab } from './RemoteTab';
import { SettingsSheet } from './SettingsSheet';
import { SleepTimerSheet } from './SleepTimerSheet';
import { TopBar } from './TopBar';
import { TouchpadTab } from './TouchpadTab';
import {
  DEFAULT_PLAYER_STATE,
  type PlayerState,
  type ProcessInfo,
} from '../types/protocol';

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

const sampleProcesses: ProcessInfo[] = [
  {
    pid: 4210,
    hwnd: 1001,
    exeName: 'dandanplay.exe',
    exePath: 'C:\\Program Files\\dandanplay\\dandanplay.exe',
    title: '弹弹play - 葬送的芙莉莲 第01集',
    category: 'player',
    profile: 'dandanplay',
    recommended: true,
    hasAudioSession: true,
  },
  {
    pid: 8820,
    hwnd: 2002,
    exeName: 'chrome.exe',
    exePath: 'C:\\Program Files\\Google\\Chrome\\chrome.exe',
    title: '哔哩哔哩 (゜-゜)つロ 干杯~ - Google Chrome',
    category: 'browser',
    profile: 'chromium',
    recommended: true,
    hasAudioSession: true,
  },
  {
    pid: 9912,
    hwnd: 3003,
    exeName: 'notepad.exe',
    exePath: 'C:\\Windows\\notepad.exe',
    title: 'notes.txt - 记事本',
    category: 'app',
    profile: 'generic',
    recommended: false,
    hasAudioSession: false,
  },
];

describe('LoginScreen', () => {
  it('auto-submits 4-digit PIN, switches to Token login, and supports quick theme cycling', async () => {
    const onVerify = vi.fn().mockResolvedValue(true);
    const onCycleTheme = vi.fn();
    render(
      <LoginScreen
        error={null}
        themeMode="system"
        onCycleTheme={onCycleTheme}
        onVerify={onVerify}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /切换主题/ }));
    expect(onCycleTheme).toHaveBeenCalledTimes(1);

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

describe('TopBar', () => {
  it('displays bound process name when adapter is process and supports quick theme cycle', () => {
    const onCycleTheme = vi.fn();
    const onOpenAdapterSheet = vi.fn();

    render(
      <TopBar
        status="connected"
        latencyMs={14}
        playerState={{
          ...DEFAULT_PLAYER_STATE,
          adapter: 'process',
          adapterMode: 'process',
          connected: true,
          targetProcess: sampleProcesses[0],
        }}
        themeMode="light"
        wakeLockSupported={true}
        wakeLockActive={false}
        onCycleTheme={onCycleTheme}
        onToggleWakeLock={vi.fn()}
        onOpenAdapterSheet={onOpenAdapterSheet}
        onOpenSleepSheet={vi.fn()}
        onOpenSettingsSheet={vi.fn()}
        onReconnect={vi.fn()}
      />,
    );

    expect(screen.getByText('dandanplay.exe')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: '连接状态与播放器适配器' }));
    expect(onOpenAdapterSheet).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /切换主题/ }));
    expect(onCycleTheme).toHaveBeenCalledTimes(1);
  });

  it('displays Chinese label and extension badge for browser adapter', () => {
    render(
      <TopBar
        status="connected"
        latencyMs={8}
        playerState={{
          ...DEFAULT_PLAYER_STATE,
          adapter: 'browser',
          adapterMode: 'auto',
          connected: true,
          browserExtensionConnected: true,
        }}
        themeMode="system"
        wakeLockSupported={false}
        wakeLockActive={false}
        onCycleTheme={vi.fn()}
        onToggleWakeLock={vi.fn()}
        onOpenAdapterSheet={vi.fn()}
        onOpenSleepSheet={vi.fn()}
        onOpenSettingsSheet={vi.fn()}
        onReconnect={vi.fn()}
      />,
    );

    expect(screen.getByText('浏览器')).toBeInTheDocument();
    expect(screen.getByText('扩展')).toBeInTheDocument();
    expect(screen.queryByText('自动')).not.toBeInTheDocument();
  });
});

describe('AdapterSheet and Process Picker', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders expanded adapters with availability pills and allows searching, binding, and unbinding PC processes', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockImplementation(async (input) => {
      const url = typeof input === 'string' ? input : input.toString();
      if (url.includes('/api/adapters')) {
        return new Response(
          JSON.stringify({
            mode: 'auto',
            active: 'browser',
            adapters: [
              { name: 'browser', displayName: '浏览器扩展 / 网页视频', available: true, active: true },
              { name: 'mpv', displayName: 'MPV', available: true, active: false },
              { name: 'mpc', displayName: 'MPC-HC / BE', available: false, active: false },
              { name: 'kodi', displayName: 'Kodi', available: false, active: false },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      if (url.includes('/api/processes')) {
        return new Response(
          JSON.stringify({
            selected: sampleProcesses[1],
            processes: sampleProcesses,
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } },
        );
      }
      return new Response('{}', { status: 200 });
    });

    const onSelectMode = vi.fn().mockResolvedValue(undefined);
    const onSelectProcess = vi.fn().mockResolvedValue(true);
    const onClose = vi.fn();

    render(
      <AdapterSheet
        open={true}
        token="tok123"
        currentMode="auto"
        activeAdapter="browser"
        targetProcess={sampleProcesses[1]}
        browserExtensionConnected={true}
        onClose={onClose}
        onSelectMode={onSelectMode}
        onSelectProcess={onSelectProcess}
      />,
    );

    // Expanded adapter list & extension tip
    expect(screen.getByText('自动检测')).toBeInTheDocument();
    expect(screen.getByText('浏览器扩展 / 网页视频')).toBeInTheDocument();
    expect(screen.getByText('MPC-HC / BE')).toBeInTheDocument();
    expect(screen.getByText('Kodi')).toBeInTheDocument();
    expect(screen.getByText('指定进程')).toBeInTheDocument();
    expect(screen.getByText('全局快捷键')).toBeInTheDocument();
    expect(screen.getByText('extension/')).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('扩展已连')).toBeInTheDocument();
      expect(screen.getByText('可用')).toBeInTheDocument();
    });

    // Switch to PC Processes tab
    fireEvent.click(screen.getByRole('tab', { name: /选择进程/ }));

    await waitFor(() => {
      expect(screen.getByText('dandanplay.exe')).toBeInTheDocument();
      expect(screen.getByText('notepad.exe')).toBeInTheDocument();
      expect(screen.getByText('当前已绑定进程')).toBeInTheDocument();
    });

    // Category badges & active audio badge
    expect(screen.getByText('播放器')).toBeInTheDocument();
    expect(screen.getByText('浏览器')).toBeInTheDocument();
    expect(screen.getByText('窗口')).toBeInTheDocument();
    expect(screen.getAllByLabelText('音频活跃').length).toBe(2);

    // Search filter narrows list
    const searchInput = screen.getByLabelText('搜索 PC 进程或窗口标题');
    fireEvent.change(searchInput, { target: { value: '芙莉莲' } });
    expect(screen.getByText('dandanplay.exe')).toBeInTheDocument();
    expect(screen.queryByText('notepad.exe')).not.toBeInTheDocument();

    // Tapping a process binds it
    fireEvent.click(screen.getByRole('button', { name: /dandanplay\.exe/ }));
    await waitFor(() => {
      expect(onSelectProcess).toHaveBeenCalledWith({
        pid: 4210,
        hwnd: 1001,
        exeName: 'dandanplay.exe',
      });
      expect(onClose).toHaveBeenCalled();
    });

    // Tapping 解除绑定 unbinds with pid: null
    fireEvent.click(screen.getByRole('button', { name: /解除绑定/ }));
    await waitFor(() => {
      expect(onSelectProcess).toHaveBeenCalledWith({ pid: null });
    });

    expect(fetchMock).toHaveBeenCalled();
  });
});

describe('SettingsSheet', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders 3-way Theme switcher and invokes onThemeModeChange', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ interfaces: [], selectedIp: '' }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      }),
    );

    const onThemeModeChange = vi.fn();

    render(
      <SettingsSheet
        open={true}
        token="tok123"
        skipOpSeconds={85}
        touchpadSensitivity={1.5}
        adapterMode="auto"
        activeAdapter="mpv"
        themeMode="system"
        resolvedTheme="light"
        wakeLockSupported={true}
        wakeLockActive={false}
        requireAuth={true}
        onClose={vi.fn()}
        onUpdateSkipOp={vi.fn().mockResolvedValue(undefined)}
        onSensitivityChange={vi.fn()}
        onThemeModeChange={onThemeModeChange}
        onOpenAdapterSheet={vi.fn()}
        onToggleWakeLock={vi.fn()}
        onLogout={vi.fn()}
        onNotify={vi.fn()}
      />,
    );

    expect(screen.getByRole('radio', { name: '跟随系统' })).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(screen.getByRole('radio', { name: '暗色' }));
    expect(onThemeModeChange).toHaveBeenCalledWith('dark');

    fireEvent.click(screen.getByRole('radio', { name: '亮色' }));
    expect(onThemeModeChange).toHaveBeenCalledWith('light');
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
