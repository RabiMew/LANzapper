export type ThemeMode = 'system' | 'light' | 'dark';
export type ResolvedTheme = 'light' | 'dark';

export type AdapterId =
  | 'browser'
  | 'mpv'
  | 'potplayer'
  | 'vlc'
  | 'mpc'
  | 'kodi'
  | 'process'
  | 'keysim'
  | string;

export type AdapterMode =
  | 'auto'
  | 'browser'
  | 'mpv'
  | 'potplayer'
  | 'vlc'
  | 'mpc'
  | 'kodi'
  | 'process'
  | 'keysim';

export type PowerAction = 'sleep' | 'screen_off' | 'shutdown';
export type SleepTimerMode = 'countdown' | 'after_episode' | 'cancel';
export type ProcessCategory = 'player' | 'browser' | 'app';

export interface ProcessInfo {
  pid: number;
  hwnd: number;
  exeName: string;
  exePath: string;
  title: string;
  category: ProcessCategory;
  profile: string;
  recommended: boolean;
  hasAudioSession: boolean;
}

export interface ProcessesResponse {
  selected: ProcessInfo | null;
  processes: ProcessInfo[];
}

export interface SelectProcessTarget {
  pid: number | null;
  hwnd?: number | null;
  exeName?: string | null;
}

export interface SelectProcessResponse {
  ok: boolean;
  selected: ProcessInfo | null;
  mode?: AdapterMode;
}

export interface TrackInfo {
  id: number;
  title: string;
  lang?: string;
  selected: boolean;
}

export interface AdapterCapabilities {
  bidirectional: boolean;
  seekAbsolute: boolean;
  tracks: boolean;
  screenshot: boolean;
  speed: boolean;
  playlist: boolean;
}

export interface SleepTimerState {
  active: boolean;
  mode: 'countdown' | 'after_episode' | null;
  remainingSeconds: number;
  powerAction: PowerAction;
}

export interface PlayerState {
  adapter: AdapterId;
  adapterMode: AdapterMode;
  connected: boolean;
  title: string;
  paused: boolean;
  position: number;
  duration: number;
  volume: number;
  muted: boolean;
  fullscreen: boolean;
  speed: number;
  subDelay: number;
  subtitles: TrackInfo[];
  audioTracks: TrackInfo[];
  capabilities: AdapterCapabilities;
  sleepTimer: SleepTimerState;
  targetProcess?: ProcessInfo | null;
  browserExtensionConnected?: boolean;
}

export const DEFAULT_PLAYER_STATE: PlayerState = {
  adapter: 'keysim',
  adapterMode: 'auto',
  connected: false,
  title: '',
  paused: true,
  position: 0,
  duration: 0,
  volume: 50,
  muted: false,
  fullscreen: false,
  speed: 1.0,
  subDelay: 0,
  subtitles: [],
  audioTracks: [],
  capabilities: {
    bidirectional: false,
    seekAbsolute: false,
    tracks: false,
    screenshot: true,
    speed: false,
    playlist: true,
  },
  sleepTimer: {
    active: false,
    mode: null,
    remainingSeconds: 0,
    powerAction: 'sleep',
  },
  targetProcess: null,
  browserExtensionConnected: false,
};

export type ConnectionStatus =
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'disconnected'
  | 'unauthorized';

export type CommandAction =
  | 'play_pause'
  | 'play'
  | 'pause'
  | 'seek'
  | 'set_volume'
  | 'toggle_mute'
  | 'toggle_fullscreen'
  | 'set_speed'
  | 'next_episode'
  | 'prev_episode'
  | 'cycle_subtitle'
  | 'set_subtitle'
  | 'adjust_subtitle_delay'
  | 'cycle_audio'
  | 'set_audio'
  | 'screenshot'
  | 'mouse_move'
  | 'mouse_click'
  | 'mouse_scroll'
  | 'send_text'
  | 'send_key'
  | 'open_file'
  | 'set_adapter'
  | 'select_process'
  | 'set_sleep_timer'
  | 'get_state';

export interface WsCommandMessage {
  type: 'command';
  requestId: string;
  action: CommandAction;
  payload: Record<string, unknown>;
}

export interface WsCommandResult {
  type: 'command_result';
  requestId: string;
  ok: boolean;
  action: string;
  data?: Record<string, unknown> | null;
  error?: string | null;
}

export interface WsStateSync {
  type: 'state_sync';
  payload: Partial<PlayerState>;
}

export interface WsPongMessage {
  type: 'pong';
  ts?: number;
}

export type WsServerMessage = WsStateSync | WsCommandResult | WsPongMessage;

export interface HealthResponse {
  ok: boolean;
  status?: string;
  version?: string;
  requireAuth: boolean;
  adapter?: string;
}

export interface AuthVerifyResponse {
  ok: boolean;
  token?: string;
  error?: string;
}

export interface NetworkInterface {
  name: string;
  ip: string;
  isVirtual: boolean;
  recommended: boolean;
  selected?: boolean;
}

export interface InterfacesResponse {
  interfaces: NetworkInterface[];
  selectedIp: string;
}

export interface QrResponse {
  url: string;
  ip: string;
  port: number;
  pin?: string;
  dataUrl: string;
}

export interface AdapterInfo {
  name: string;
  displayName: string;
  available: boolean;
  active: boolean;
  capabilities?: AdapterCapabilities;
}

export interface AdaptersResponse {
  mode: AdapterMode;
  active: string;
  adapters: AdapterInfo[];
}

export interface AppConfig {
  skipOpSeconds: number;
  adapterMode: AdapterMode;
  preferredIp: string;
  requireAuth: boolean;
  port: number;
  mediaDirs: string[];
  theme?: ThemeMode;
  mpcUrl?: string;
  kodiUrl?: string;
}

export interface FileEntry {
  name: string;
  path: string;
  isDir: boolean;
  size: number;
  ext?: string;
  modified?: number;
}

export interface FileRoot {
  name: string;
  path: string;
}

export interface FileBrowseResponse {
  path: string;
  parent: string | null;
  roots: FileRoot[];
  breadcrumbs: FileRoot[];
  entries: FileEntry[];
}

export interface ScreenshotResult {
  filename: string;
  url: string;
  path?: string;
}

export type ActiveTab = 'remote' | 'touchpad' | 'episodes';
