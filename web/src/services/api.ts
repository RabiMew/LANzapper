import type {
  AdapterMode,
  AdaptersResponse,
  AppConfig,
  AuthVerifyResponse,
  FileBrowseResponse,
  FileEntry,
  FileRoot,
  HealthResponse,
  InterfacesResponse,
  NetworkInterface,
  ProcessCategory,
  ProcessInfo,
  ProcessesResponse,
  QrResponse,
  SelectProcessResponse,
  SelectProcessTarget,
  ThemeMode,
} from '../types/protocol';

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

function makeHeaders(token: string | null, hasBody = false): Record<string, string> {
  const headers: Record<string, string> = {};
  if (token) {
    headers['X-LANzapper-Token'] = token;
  }
  if (hasBody) {
    headers['Content-Type'] = 'application/json';
  }
  return headers;
}

async function requestJson<T>(
  url: string,
  options: RequestInit & { token?: string | null } = {},
): Promise<T> {
  const { token = null, ...fetchOptions } = options;
  const hasBody = fetchOptions.body !== undefined;
  const res = await fetch(url, {
    ...fetchOptions,
    headers: {
      ...makeHeaders(token, hasBody),
      ...(fetchOptions.headers as Record<string, string> | undefined),
    },
  });

  const text = await res.text();
  let parsed: unknown = null;
  if (text) {
    try {
      parsed = JSON.parse(text);
    } catch {
      parsed = { detail: text };
    }
  }

  if (!res.ok) {
    const errObj = parsed as Record<string, unknown> | null;
    const message =
      (typeof errObj?.detail === 'string' && errObj.detail) ||
      (typeof errObj?.error === 'string' && errObj.error) ||
      `请求失败 (${res.status})`;
    throw new ApiError(res.status, message);
  }

  return parsed as T;
}

function parseProcessCategory(raw: unknown): ProcessCategory {
  if (raw === 'player' || raw === 'browser' || raw === 'app') {
    return raw;
  }
  return 'app';
}

export function parseProcessInfo(raw: unknown): ProcessInfo | null {
  if (!raw || typeof raw !== 'object') return null;
  const rec = raw as Record<string, unknown>;
  const pid = Number(rec.pid ?? 0);
  if (!Number.isFinite(pid) || pid <= 0) return null;
  return {
    pid,
    hwnd: Number(rec.hwnd ?? 0) || 0,
    exeName: String(rec.exeName ?? rec.exe_name ?? ''),
    exePath: String(rec.exePath ?? rec.exe_path ?? ''),
    title: String(rec.title ?? ''),
    category: parseProcessCategory(rec.category),
    profile: String(rec.profile ?? 'generic'),
    recommended: Boolean(rec.recommended ?? false),
    hasAudioSession: Boolean(rec.hasAudioSession ?? rec.has_audio_session ?? false),
  };
}

function parseThemeMode(raw: unknown): ThemeMode | undefined {
  if (raw === 'system' || raw === 'light' || raw === 'dark') {
    return raw;
  }
  return undefined;
}

export async function getHealth(): Promise<HealthResponse> {
  const raw = await requestJson<Record<string, unknown>>('/api/health');
  return {
    ok: raw.ok !== false,
    status: typeof raw.status === 'string' ? raw.status : 'ok',
    version: typeof raw.version === 'string' ? raw.version : undefined,
    requireAuth: Boolean(raw.requireAuth ?? raw.require_auth ?? true),
    adapter: typeof raw.adapter === 'string' ? raw.adapter : undefined,
  };
}

export async function verifyAuth(payload: {
  pin?: string;
  token?: string;
}): Promise<AuthVerifyResponse> {
  const raw = await requestJson<Record<string, unknown>>('/api/auth/verify', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
  return {
    ok: Boolean(raw.ok),
    token: typeof raw.token === 'string' ? raw.token : undefined,
    error: typeof raw.error === 'string' ? raw.error : undefined,
  };
}

export async function getInterfaces(token: string | null): Promise<InterfacesResponse> {
  const raw = await requestJson<Record<string, unknown>>('/api/interfaces', { token });
  const rawList = Array.isArray(raw.interfaces)
    ? raw.interfaces
    : Array.isArray(raw)
      ? raw
      : [];

  const interfaces: NetworkInterface[] = rawList.map((item) => {
    const rec = item as Record<string, unknown>;
    return {
      name: String(rec.name ?? ''),
      ip: String(rec.ip ?? ''),
      isVirtual: Boolean(rec.isVirtual ?? rec.is_virtual ?? false),
      recommended: Boolean(rec.recommended ?? false),
      selected: Boolean(rec.selected ?? false),
    };
  });

  const selectedIp =
    (typeof raw.selectedIp === 'string' && raw.selectedIp) ||
    (typeof raw.selected_ip === 'string' && raw.selected_ip) ||
    (typeof raw.activeIp === 'string' && raw.activeIp) ||
    interfaces.find((i) => i.selected)?.ip ||
    interfaces.find((i) => i.recommended)?.ip ||
    interfaces[0]?.ip ||
    '';

  return { interfaces, selectedIp };
}

export async function selectInterface(token: string | null, ip: string): Promise<void> {
  await requestJson('/api/interfaces/select', {
    method: 'POST',
    token,
    body: JSON.stringify({ ip }),
  });
}

export async function getQrJson(token: string | null): Promise<QrResponse> {
  const raw = await requestJson<Record<string, unknown>>('/api/qr?format=json', { token });
  return {
    url: String(raw.url ?? ''),
    ip: String(raw.ip ?? ''),
    port: Number(raw.port ?? 8765),
    pin: typeof raw.pin === 'string' ? raw.pin : undefined,
    dataUrl: String(raw.dataUrl ?? raw.data_url ?? raw.qr ?? raw.image ?? ''),
  };
}

export async function getAdapters(token: string | null): Promise<AdaptersResponse> {
  const raw = await requestJson<Record<string, unknown>>('/api/adapters', { token });
  const rawList = Array.isArray(raw.adapters) ? raw.adapters : [];
  return {
    mode: String(raw.mode ?? raw.adapterMode ?? 'auto') as AdapterMode,
    active: String(raw.active ?? raw.activeAdapter ?? 'keysim'),
    adapters: rawList.map((item) => {
      const rec = item as Record<string, unknown>;
      return {
        name: String(rec.name ?? ''),
        displayName: String(rec.displayName ?? rec.display_name ?? rec.name ?? ''),
        available: Boolean(rec.available ?? false),
        active: Boolean(rec.active ?? false),
      };
    }),
  };
}

export async function selectAdapter(
  token: string | null,
  mode: AdapterMode,
): Promise<void> {
  await requestJson('/api/adapters/select', {
    method: 'POST',
    token,
    body: JSON.stringify({ mode }),
  });
}

export async function getProcesses(token: string | null): Promise<ProcessesResponse> {
  const raw = await requestJson<Record<string, unknown>>('/api/processes', { token });
  const rawList = Array.isArray(raw.processes)
    ? raw.processes
    : Array.isArray(raw)
      ? raw
      : [];
  const processes = rawList
    .map((item) => parseProcessInfo(item))
    .filter((item): item is ProcessInfo => item !== null);
  const selected = parseProcessInfo(raw.selected);
  return { selected, processes };
}

export async function selectProcess(
  token: string | null,
  target: SelectProcessTarget,
): Promise<SelectProcessResponse> {
  const body: Record<string, unknown> = {
    pid: target.pid,
  };
  if (target.hwnd !== undefined) {
    body.hwnd = target.hwnd;
  }
  if (target.exeName !== undefined) {
    body.exeName = target.exeName;
  }

  const raw = await requestJson<Record<string, unknown>>('/api/processes/select', {
    method: 'POST',
    token,
    body: JSON.stringify(body),
  });

  return {
    ok: raw.ok !== false,
    selected: parseProcessInfo(raw.selected),
    mode: typeof raw.mode === 'string' ? (raw.mode as AdapterMode) : undefined,
  };
}

export async function getConfig(token: string | null): Promise<AppConfig> {
  const raw = await requestJson<Record<string, unknown>>('/api/config', { token });
  return {
    skipOpSeconds: Number(raw.skipOpSeconds ?? raw.skip_op_seconds ?? 85),
    adapterMode: String(raw.adapterMode ?? raw.adapter_mode ?? 'auto') as AdapterMode,
    preferredIp: String(raw.preferredIp ?? raw.preferred_ip ?? ''),
    requireAuth: Boolean(raw.requireAuth ?? raw.require_auth ?? true),
    port: Number(raw.port ?? 8765),
    mediaDirs: Array.isArray(raw.mediaDirs)
      ? raw.mediaDirs.map(String)
      : Array.isArray(raw.media_dirs)
        ? raw.media_dirs.map(String)
        : [],
    theme: parseThemeMode(raw.theme),
    mpcUrl:
      typeof raw.mpcUrl === 'string'
        ? raw.mpcUrl
        : typeof raw.mpc_url === 'string'
          ? raw.mpc_url
          : undefined,
    kodiUrl:
      typeof raw.kodiUrl === 'string'
        ? raw.kodiUrl
        : typeof raw.kodi_url === 'string'
          ? raw.kodi_url
          : undefined,
  };
}

export async function patchConfig(
  token: string | null,
  patch: Partial<{
    skipOpSeconds: number;
    adapterMode: AdapterMode;
    preferredIp: string;
    theme: ThemeMode;
    mpcUrl: string;
    kodiUrl: string;
  }>,
): Promise<AppConfig> {
  const body: Record<string, unknown> = {};
  if (patch.skipOpSeconds !== undefined) {
    body.skip_op_seconds = patch.skipOpSeconds;
    body.skipOpSeconds = patch.skipOpSeconds;
  }
  if (patch.adapterMode !== undefined) {
    body.adapter_mode = patch.adapterMode;
    body.adapterMode = patch.adapterMode;
  }
  if (patch.preferredIp !== undefined) {
    body.preferred_ip = patch.preferredIp;
    body.preferredIp = patch.preferredIp;
  }
  if (patch.theme !== undefined) {
    body.theme = patch.theme;
  }
  if (patch.mpcUrl !== undefined) {
    body.mpcUrl = patch.mpcUrl;
    body.mpc_url = patch.mpcUrl;
  }
  if (patch.kodiUrl !== undefined) {
    body.kodiUrl = patch.kodiUrl;
    body.kodi_url = patch.kodiUrl;
  }

  const raw = await requestJson<Record<string, unknown>>('/api/config', {
    method: 'PATCH',
    token,
    body: JSON.stringify(body),
  });

  return {
    skipOpSeconds: Number(raw.skipOpSeconds ?? raw.skip_op_seconds ?? patch.skipOpSeconds ?? 85),
    adapterMode: String(
      raw.adapterMode ?? raw.adapter_mode ?? patch.adapterMode ?? 'auto',
    ) as AdapterMode,
    preferredIp: String(raw.preferredIp ?? raw.preferred_ip ?? patch.preferredIp ?? ''),
    requireAuth: Boolean(raw.requireAuth ?? raw.require_auth ?? true),
    port: Number(raw.port ?? 8765),
    mediaDirs: Array.isArray(raw.mediaDirs)
      ? raw.mediaDirs.map(String)
      : Array.isArray(raw.media_dirs)
        ? raw.media_dirs.map(String)
        : [],
    theme: parseThemeMode(raw.theme) ?? patch.theme,
    mpcUrl:
      typeof raw.mpcUrl === 'string'
        ? raw.mpcUrl
        : typeof raw.mpc_url === 'string'
          ? raw.mpc_url
          : patch.mpcUrl,
    kodiUrl:
      typeof raw.kodiUrl === 'string'
        ? raw.kodiUrl
        : typeof raw.kodi_url === 'string'
          ? raw.kodi_url
          : patch.kodiUrl,
  };
}

export async function browseFiles(
  token: string | null,
  path?: string,
): Promise<FileBrowseResponse> {
  const query = path ? `?path=${encodeURIComponent(path)}` : '';
  const raw = await requestJson<Record<string, unknown>>(`/api/files${query}`, { token });

  const rawRoots = Array.isArray(raw.roots) ? raw.roots : [];
  const roots: FileRoot[] = rawRoots.map((r) => {
    if (typeof r === 'string') {
      const parts = r.replace(/[/\\]+$/, '').split(/[/\\]/);
      return { name: parts[parts.length - 1] || r, path: r };
    }
    const rec = r as Record<string, unknown>;
    const rPath = String(rec.path ?? '');
    const parts = rPath.replace(/[/\\]+$/, '').split(/[/\\]/);
    return {
      name: String(rec.name ?? parts[parts.length - 1] ?? rPath),
      path: rPath,
    };
  });

  const rawEntries = Array.isArray(raw.entries)
    ? raw.entries
    : Array.isArray(raw.items)
      ? raw.items
      : [];

  const entries: FileEntry[] = rawEntries.map((item) => {
    const rec = item as Record<string, unknown>;
    return {
      name: String(rec.name ?? ''),
      path: String(rec.path ?? ''),
      isDir: Boolean(rec.isDir ?? rec.is_dir ?? rec.type === 'dir'),
      size: Number(rec.size ?? 0),
      ext: typeof rec.ext === 'string' ? rec.ext : undefined,
      modified: typeof rec.modified === 'number' ? rec.modified : undefined,
    };
  });

  const rawBreadcrumbs = Array.isArray(raw.breadcrumbs) ? raw.breadcrumbs : [];
  const breadcrumbs: FileRoot[] = rawBreadcrumbs.map((b) => {
    const rec = b as Record<string, unknown>;
    return {
      name: String(rec.name ?? ''),
      path: String(rec.path ?? ''),
    };
  });

  return {
    path: String(raw.path ?? raw.currentPath ?? raw.current_path ?? ''),
    parent:
      typeof raw.parent === 'string' && raw.parent
        ? raw.parent
        : typeof raw.parentPath === 'string' && raw.parentPath
          ? raw.parentPath
          : null,
    roots,
    breadcrumbs,
    entries,
  };
}

export function buildAuthedAssetUrl(urlOrPath: string, token: string | null): string {
  if (!token) return urlOrPath;
  const separator = urlOrPath.includes('?') ? '&' : '?';
  return `${urlOrPath}${separator}token=${encodeURIComponent(token)}`;
}
