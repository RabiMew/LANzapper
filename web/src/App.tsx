import { useState } from 'react';
import { Loader2, Zap } from 'lucide-react';
import { AdapterSheet } from './components/AdapterSheet';
import { BottomNav } from './components/BottomNav';
import { EpisodesTab } from './components/EpisodesTab';
import { LoginScreen } from './components/LoginScreen';
import { RemoteTab } from './components/RemoteTab';
import { ScreenshotModal } from './components/ScreenshotModal';
import { SettingsSheet } from './components/SettingsSheet';
import { SleepTimerSheet } from './components/SleepTimerSheet';
import { SpeedSheet } from './components/SpeedSheet';
import { Toast } from './components/Toast';
import { TopBar } from './components/TopBar';
import { TouchpadTab } from './components/TouchpadTab';
import { TrackSheet } from './components/TrackSheet';
import { useLanZapper } from './hooks/useLanZapper';
import { useTheme } from './hooks/useTheme';
import { useWakeLock } from './hooks/useWakeLock';
import type { ActiveTab, FileEntry } from './types/protocol';
import { formatThemeModeLabel } from './utils/format';

type SheetState =
  | null
  | 'subtitle'
  | 'audio'
  | 'speed'
  | 'sleep'
  | 'adapter'
  | 'settings';

export function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>('remote');
  const [openSheet, setOpenSheet] = useState<SheetState>(null);

  const wakeLock = useWakeLock();
  const app = useLanZapper();
  const theme = useTheme({
    onPersistRemote: app.syncThemeConfig,
  });

  const handleCycleTheme = () => {
    const next = theme.cycleThemeMode();
    app.showToast(`主题已切换：${formatThemeModeLabel(next)}`, 'info');
  };

  const handleToggleWakeLock = async () => {
    const enabled = await wakeLock.toggle();
    app.showToast(enabled ? '已开启屏幕常亮' : '已关闭屏幕常亮', 'info');
  };

  const handleOpenFile = async (entry: FileEntry) => {
    const res = await app.sendCommand('open_file', { path: entry.path });
    if (res?.ok) {
      app.showToast(`正在播放：${entry.name}`, 'success');
      setActiveTab('remote');
    }
  };

  if (!app.authReady) {
    return (
      <div className="flex h-[100dvh] w-full flex-col items-center justify-center gap-3 bg-lz-bg text-lz-text">
        <div className="flex h-14 w-14 items-center justify-center rounded-2xl border border-indigo-500/25 bg-indigo-50 dark:border-indigo-400/25 dark:bg-indigo-500/10">
          <Zap className="h-7 w-7 text-indigo-600 dark:text-indigo-400" />
        </div>
        <div className="flex items-center gap-2 text-xs text-lz-secondary">
          <Loader2 className="h-3.5 w-3.5 animate-spin text-indigo-600 dark:text-indigo-400" />
          <span>正在连接 LANzapper…</span>
        </div>
      </div>
    );
  }

  if (app.needsAuth) {
    return (
      <>
        <Toast toast={app.toast} />
        <LoginScreen
          error={app.authError}
          themeMode={theme.themeMode}
          onCycleTheme={handleCycleTheme}
          onVerify={app.submitAuth}
        />
      </>
    );
  }

  return (
    <div className="flex h-[100dvh] w-full flex-col overflow-hidden bg-lz-bg text-lz-text">
      <Toast toast={app.toast} />

      <TopBar
        status={app.connectionStatus}
        latencyMs={app.latencyMs}
        playerState={app.playerState}
        themeMode={theme.themeMode}
        wakeLockSupported={wakeLock.supported}
        wakeLockActive={wakeLock.active}
        onCycleTheme={handleCycleTheme}
        onToggleWakeLock={() => void handleToggleWakeLock()}
        onOpenAdapterSheet={() => setOpenSheet('adapter')}
        onOpenSleepSheet={() => setOpenSheet('sleep')}
        onOpenSettingsSheet={() => setOpenSheet('settings')}
        onReconnect={app.reconnectNow}
      />

      <main className="min-h-0 flex-1 overflow-hidden">
        {activeTab === 'remote' && (
          <RemoteTab
            playerState={app.playerState}
            displayPosition={app.displayPosition}
            setDisplayPosition={app.setDisplayPosition}
            skipOpSeconds={app.skipOpSeconds}
            screenshotLoading={app.screenshotLoading}
            onSendCommand={app.sendCommand}
            onSendFireAndForget={app.sendFireAndForget}
            onCaptureScreenshot={() => void app.captureScreenshot()}
            onOpenSubtitles={() => setOpenSheet('subtitle')}
            onOpenAudio={() => setOpenSheet('audio')}
            onOpenSpeed={() => setOpenSheet('speed')}
          />
        )}

        {activeTab === 'touchpad' && (
          <TouchpadTab
            sensitivity={app.touchpadSensitivity}
            onSensitivityChange={app.setTouchpadSensitivity}
            onSendCommand={app.sendCommand}
            onSendFireAndForget={app.sendFireAndForget}
          />
        )}

        {activeTab === 'episodes' && (
          <EpisodesTab
            token={app.token}
            currentTitle={app.playerState.title}
            onUnauthorized={app.handleUnauthorized}
            onOpenFile={handleOpenFile}
          />
        )}
      </main>

      <BottomNav activeTab={activeTab} onChange={setActiveTab} />

      {/* Bottom Sheets & Modals */}
      <TrackSheet
        open={openSheet === 'subtitle'}
        kind="subtitle"
        tracks={app.playerState.subtitles}
        subDelay={app.playerState.subDelay}
        onClose={() => setOpenSheet(null)}
        onSendCommand={app.sendCommand}
      />

      <TrackSheet
        open={openSheet === 'audio'}
        kind="audio"
        tracks={app.playerState.audioTracks}
        onClose={() => setOpenSheet(null)}
        onSendCommand={app.sendCommand}
      />

      <SpeedSheet
        open={openSheet === 'speed'}
        currentSpeed={app.playerState.speed}
        onClose={() => setOpenSheet(null)}
        onSelectSpeed={(rate) => void app.sendCommand('set_speed', { value: rate })}
      />

      <SleepTimerSheet
        open={openSheet === 'sleep'}
        sleepTimer={app.playerState.sleepTimer}
        onClose={() => setOpenSheet(null)}
        onConfigure={app.configureSleepTimer}
      />

      <AdapterSheet
        open={openSheet === 'adapter'}
        token={app.token}
        currentMode={app.playerState.adapterMode}
        activeAdapter={app.playerState.adapter}
        targetProcess={app.playerState.targetProcess}
        browserExtensionConnected={app.playerState.browserExtensionConnected}
        onClose={() => setOpenSheet(null)}
        onSelectMode={app.setAdapterMode}
        onSelectProcess={app.selectTargetProcess}
        onUnauthorized={app.handleUnauthorized}
      />

      <SettingsSheet
        open={openSheet === 'settings'}
        token={app.token}
        skipOpSeconds={app.skipOpSeconds}
        touchpadSensitivity={app.touchpadSensitivity}
        adapterMode={app.playerState.adapterMode}
        activeAdapter={app.playerState.adapter}
        targetProcess={app.playerState.targetProcess}
        themeMode={theme.themeMode}
        resolvedTheme={theme.resolvedTheme}
        wakeLockSupported={wakeLock.supported}
        wakeLockActive={wakeLock.active}
        requireAuth={app.requireAuth}
        onClose={() => setOpenSheet(null)}
        onUpdateSkipOp={app.updateSkipOpSeconds}
        onSensitivityChange={app.setTouchpadSensitivity}
        onThemeModeChange={(mode) => {
          theme.setThemeMode(mode);
          app.showToast(`主题已设为：${formatThemeModeLabel(mode)}`, 'info');
        }}
        onOpenAdapterSheet={() => setOpenSheet('adapter')}
        onToggleWakeLock={() => void handleToggleWakeLock()}
        onLogout={app.logout}
        onNotify={app.showToast}
      />

      <ScreenshotModal
        screenshot={app.screenshot}
        onClose={() => app.setScreenshot(null)}
      />
    </div>
  );
}

export default App;
