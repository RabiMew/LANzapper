/* global chrome */
/**
 * LANzapper Browser Bridge - Manifest V3 Background Service Worker
 *
 * Maintains a persistent WebSocket bridge to the local LANzapper PC server
 * (`/ws/extension?token=...`), tracks the best active webpage `<video>` tab,
 * pushes real-time playback state snapshots, and relays remote control commands
 * (including screenshot fallback via `chrome.tabs.captureVisibleTab`).
 */

'use strict';

const EXTENSION_VERSION = '0.1.0';
const DEFAULT_SERVER_URL = 'http://127.0.0.1:8765';
const KEEPALIVE_ALARM = 'lanzapper-keepalive';
const RECONNECT_ALARM = 'lanzapper-reconnect';
const HEARTBEAT_INTERVAL_MS = 20000;
const STATE_TICK_INTERVAL_MS = 1000;
const RECONNECT_DELAYS_MS = [1000, 2000, 4000, 8000, 15000, 30000];
const WS_CLOSE_UNAUTHORIZED = 4401;

const DEFAULT_SETTINGS = Object.freeze({
  serverUrl: DEFAULT_SERVER_URL,
  token: '',
  autoConnect: true,
});

let settings = { ...DEFAULT_SETTINGS };
let ws = null;
let connectionStatus = 'disconnected'; // 'disconnected' | 'connecting' | 'connected' | 'auth_error' | 'error'
let lastError = '';
let lastConnectedAt = 0;
let manualDisconnect = false;
let reconnectAttempt = 0;
let reconnectTimer = null;
let heartbeatTimer = null;
let stateTickTimer = null;

/**
 * Map<number, {
 *   tabId: number,
 *   windowId: number | null,
 *   hasVideo: boolean,
 *   state: object,
 *   updatedAt: number,
 *   lastPlayingAt: number,
 *   lastActiveAt: number,
 * }>
 */
const videoTabs = new Map();
let activeTabId = null;
let preferredTabId = null;
let lastBoundTabId = null;
let lastPushedStateJson = '';
let lastPushedAt = 0;
let initPromise = null;

function isWebUrl(url) {
  return typeof url === 'string' && (url.startsWith('http://') || url.startsWith('https://'));
}

function normalizeServerHttpUrl(rawUrl) {
  let trimmed = String(rawUrl || '').trim();
  if (!trimmed) {
    trimmed = DEFAULT_SERVER_URL;
  }
  if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(trimmed)) {
    trimmed = `http://${trimmed}`;
  }
  trimmed = trimmed.replace(/^ws:\/\//i, 'http://').replace(/^wss:\/\//i, 'https://');
  try {
    const parsed = new URL(trimmed);
    const cleanPath = parsed.pathname.replace(/\/+$/, '').replace(/\/ws\/extension$/i, '');
    return `${parsed.protocol}//${parsed.host}${cleanPath}`;
  } catch {
    return DEFAULT_SERVER_URL;
  }
}

function buildExtensionWsUrl(serverUrl, token) {
  const httpUrl = normalizeServerHttpUrl(serverUrl);
  const parsed = new URL(httpUrl);
  const wsProtocol = parsed.protocol === 'https:' ? 'wss:' : 'ws:';
  const basePath = parsed.pathname.replace(/\/+$/, '');
  const cleanToken = String(token || '').trim();
  const query = cleanToken ? `?token=${encodeURIComponent(cleanToken)}` : '';
  return `${wsProtocol}//${parsed.host}${basePath}/ws/extension${query}`;
}

function makeEmptyStatePayload() {
  return {
    connected: false,
    tabId: null,
    url: '',
    site: 'generic',
    title: '',
    paused: true,
    position: 0,
    duration: 0,
    volume: 100,
    muted: false,
    fullscreen: false,
    speed: 1.0,
    subtitles: [],
    audioTracks: [],
  };
}

function normalizeStatePayload(rawState, tabId) {
  if (!rawState || typeof rawState !== 'object') {
    return makeEmptyStatePayload();
  }
  const subtitles = Array.isArray(rawState.subtitles)
    ? rawState.subtitles.map((t, idx) => ({
        id: Number.isFinite(Number(t.id)) ? Number(t.id) : idx,
        title: String(t.title ?? ''),
        lang: String(t.lang ?? ''),
        selected: Boolean(t.selected),
      }))
    : [];
  const audioTracks = Array.isArray(rawState.audioTracks)
    ? rawState.audioTracks.map((t, idx) => ({
        id: Number.isFinite(Number(t.id)) ? Number(t.id) : idx,
        title: String(t.title ?? ''),
        lang: String(t.lang ?? ''),
        selected: Boolean(t.selected),
      }))
    : [];

  const volumeNum = Number(rawState.volume);
  const clampedVol = Number.isFinite(volumeNum) ? Math.max(0, Math.min(100, Math.round(volumeNum))) : 100;
  const posNum = Number(rawState.position);
  const durNum = Number(rawState.duration);
  const speedNum = Number(rawState.speed);

  return {
    connected: Boolean(rawState.connected),
    tabId: tabId ?? (Number.isFinite(Number(rawState.tabId)) ? Number(rawState.tabId) : null),
    url: String(rawState.url ?? ''),
    site: String(rawState.site || 'generic'),
    title: String(rawState.title ?? ''),
    paused: Boolean(rawState.paused),
    position: Number.isFinite(posNum) && posNum >= 0 ? Number(posNum.toFixed(2)) : 0,
    duration: Number.isFinite(durNum) && durNum > 0 ? Number(durNum.toFixed(2)) : 0,
    volume: clampedVol,
    muted: Boolean(rawState.muted),
    fullscreen: Boolean(rawState.fullscreen),
    speed: Number.isFinite(speedNum) && speedNum > 0 ? Number(speedNum.toFixed(2)) : 1.0,
    subtitles,
    audioTracks,
  };
}

async function loadSettings() {
  try {
    const stored = await chrome.storage.local.get(['serverUrl', 'token', 'autoConnect', 'preferredTabId']);
    settings = {
      serverUrl: normalizeServerHttpUrl(stored.serverUrl || DEFAULT_SERVER_URL),
      token: typeof stored.token === 'string' ? stored.token.trim() : '',
      autoConnect: stored.autoConnect !== undefined ? Boolean(stored.autoConnect) : true,
    };
    preferredTabId = typeof stored.preferredTabId === 'number' ? stored.preferredTabId : null;
  } catch {
    settings = { ...DEFAULT_SETTINGS };
  }
  return settings;
}

async function saveSettings(patch) {
  settings = {
    serverUrl: normalizeServerHttpUrl(patch.serverUrl !== undefined ? patch.serverUrl : settings.serverUrl),
    token: patch.token !== undefined ? String(patch.token).trim() : settings.token,
    autoConnect: patch.autoConnect !== undefined ? Boolean(patch.autoConnect) : settings.autoConnect,
  };
  await chrome.storage.local.set({
    serverUrl: settings.serverUrl,
    token: settings.token,
    autoConnect: settings.autoConnect,
  });
  return settings;
}

function updateBadge() {
  if (!chrome.action) return;
  try {
    if (connectionStatus === 'connected') {
      const best = selectBestVideoTab();
      const text = best ? (best.state.paused ? 'II' : 'ON') : 'ON';
      chrome.action.setBadgeText({ text });
      chrome.action.setBadgeBackgroundColor({ color: '#10B981' });
    } else if (connectionStatus === 'connecting') {
      chrome.action.setBadgeText({ text: '...' });
      chrome.action.setBadgeBackgroundColor({ color: '#F59E0B' });
    } else if (connectionStatus === 'auth_error') {
      chrome.action.setBadgeText({ text: '!' });
      chrome.action.setBadgeBackgroundColor({ color: '#EF4444' });
    } else {
      chrome.action.setBadgeText({ text: '' });
    }
  } catch {
    // Ignore badge errors in headless/restricted contexts.
  }
}

function notifyPopupStatus() {
  updateBadge();
  chrome.runtime
    .sendMessage({
      type: 'status_updated',
      payload: getStatusSnapshot(),
    })
    .catch(() => {
      // Popup is usually closed; ignore "Receiving end does not exist".
    });
}

function selectBestVideoTab() {
  const candidates = [];
  for (const record of videoTabs.values()) {
    if (record.hasVideo && record.state && record.state.connected) {
      candidates.push(record);
    }
  }
  if (candidates.length === 0) {
    lastBoundTabId = null;
    return null;
  }

  if (preferredTabId !== null) {
    const pinned = candidates.find((c) => c.tabId === preferredTabId);
    if (pinned) {
      lastBoundTabId = pinned.tabId;
      return pinned;
    }
  }

  candidates.sort((a, b) => {
    const aPlaying = a.state.paused ? 0 : 1;
    const bPlaying = b.state.paused ? 0 : 1;
    if (aPlaying !== bPlaying) return bPlaying - aPlaying;

    const aActive = a.tabId === activeTabId ? 1 : 0;
    const bActive = b.tabId === activeTabId ? 1 : 0;
    if (aActive !== bActive) return bActive - aActive;

    if (a.lastPlayingAt !== b.lastPlayingAt) return b.lastPlayingAt - a.lastPlayingAt;
    if (a.lastActiveAt !== b.lastActiveAt) return b.lastActiveAt - a.lastActiveAt;
    return b.updatedAt - a.updatedAt;
  });

  lastBoundTabId = candidates[0].tabId;
  return candidates[0];
}

function getStatusSnapshot() {
  const best = selectBestVideoTab();
  const list = [];
  for (const rec of videoTabs.values()) {
    if (rec.hasVideo && rec.state && rec.state.connected) {
      list.push({
        tabId: rec.tabId,
        site: rec.state.site,
        title: rec.state.title,
        url: rec.state.url,
        paused: rec.state.paused,
        position: rec.state.position,
        duration: rec.state.duration,
        volume: rec.state.volume,
        muted: rec.state.muted,
        speed: rec.state.speed,
        selected: best ? rec.tabId === best.tabId : false,
        pinned: preferredTabId === rec.tabId,
      });
    }
  }
  return {
    status: connectionStatus,
    lastError,
    lastConnectedAt,
    serverUrl: settings.serverUrl,
    token: settings.token,
    autoConnect: settings.autoConnect,
    preferredTabId,
    activeVideo: best ? normalizeStatePayload(best.state, best.tabId) : null,
    videoTabs: list,
  };
}

function wsSend(obj) {
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    return false;
  }
  try {
    ws.send(JSON.stringify(obj));
    return true;
  } catch {
    return false;
  }
}

function pushCurrentState(force = false) {
  if (!ws || ws.readyState !== WebSocket.OPEN) {
    return false;
  }
  const best = selectBestVideoTab();
  const payload = best
    ? normalizeStatePayload(best.state, best.tabId)
    : makeEmptyStatePayload();

  const serialized = JSON.stringify(payload);
  const now = Date.now();
  if (!force && serialized === lastPushedStateJson && now - lastPushedAt < 1000) {
    return false;
  }

  const sent = wsSend({
    type: 'extension_state',
    payload,
  });
  if (sent) {
    lastPushedStateJson = serialized;
    lastPushedAt = now;
  }
  return sent;
}

function upsertTabState(tabId, windowId, rawState, hasVideo, options = {}) {
  const silent = Boolean(options.silent);
  const now = Date.now();
  const prev = videoTabs.get(tabId);
  if (!hasVideo || !rawState || !rawState.connected) {
    const wasTracked = videoTabs.has(tabId);
    videoTabs.delete(tabId);
    if (preferredTabId === tabId) {
      preferredTabId = null;
      chrome.storage.local.remove('preferredTabId').catch(() => {});
    }
    if (wasTracked && !silent) {
      pushCurrentState(true);
      notifyPopupStatus();
    }
    return;
  }

  const normalized = normalizeStatePayload(rawState, tabId);
  const isPlaying = !normalized.paused;
  const record = {
    tabId,
    windowId: windowId ?? prev?.windowId ?? null,
    hasVideo: true,
    state: normalized,
    updatedAt: now,
    lastPlayingAt: isPlaying ? now : prev?.lastPlayingAt || 0,
    lastActiveAt: tabId === activeTabId ? now : prev?.lastActiveAt || 0,
  };
  videoTabs.set(tabId, record);

  if (!silent) {
    const best = selectBestVideoTab();
    if (best && best.tabId === tabId) {
      pushCurrentState(false);
    }
    notifyPopupStatus();
  }
}

async function queryTabState(tabId, options = {}) {
  try {
    const response = await chrome.tabs.sendMessage(tabId, { type: 'content_get_state' });
    if (response && typeof response === 'object') {
      const tab = await chrome.tabs.get(tabId).catch(() => null);
      upsertTabState(tabId, tab?.windowId ?? null, response.state, Boolean(response.hasVideo), options);
      return response;
    }
  } catch {
    // Content script not present or tab not scriptable.
  }
  return null;
}

async function probeAllTabs() {
  try {
    const tabs = await chrome.tabs.query({});
    const active = tabs.find((t) => t.active);
    if (active && typeof active.id === 'number') {
      activeTabId = active.id;
    }
    const webTabs = tabs.filter((t) => typeof t.id === 'number' && isWebUrl(t.url));
    await Promise.all(webTabs.map((t) => queryTabState(t.id, { silent: true })));
  } catch {
    // Ignore tab query errors.
  }
  pushCurrentState(true);
  notifyPopupStatus();
}

function clearTimers() {
  if (reconnectTimer !== null) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (heartbeatTimer !== null) {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }
  if (stateTickTimer !== null) {
    clearInterval(stateTickTimer);
    stateTickTimer = null;
  }
}

function startActiveTimers() {
  if (heartbeatTimer !== null) clearInterval(heartbeatTimer);
  heartbeatTimer = setInterval(() => {
    if (ws && ws.readyState === WebSocket.OPEN) {
      wsSend({ type: 'ping', ts: Date.now() });
    }
  }, HEARTBEAT_INTERVAL_MS);

  if (stateTickTimer !== null) clearInterval(stateTickTimer);
  stateTickTimer = setInterval(async () => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return;
    const best = selectBestVideoTab();
    if (!best) return;
    const now = Date.now();
    // If tab timer was throttled in the background, actively query fresh state.
    if (now - best.updatedAt >= 950) {
      const res = await queryTabState(best.tabId);
      if (!res) {
        // Check if tab was closed or navigated away.
        const stillExists = await chrome.tabs.get(best.tabId).catch(() => null);
        if (!stillExists || !isWebUrl(stillExists.url)) {
          videoTabs.delete(best.tabId);
          pushCurrentState(true);
          notifyPopupStatus();
          return;
        }
      }
    }
    if (now - lastPushedAt >= 950) {
      pushCurrentState(true);
    }
  }, STATE_TICK_INTERVAL_MS);
}

function scheduleReconnect() {
  if (manualDisconnect || !settings.autoConnect || connectionStatus === 'auth_error') {
    return;
  }
  if (reconnectTimer !== null) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  const idx = Math.min(reconnectAttempt, RECONNECT_DELAYS_MS.length - 1);
  const delayMs = RECONNECT_DELAYS_MS[idx];
  reconnectAttempt += 1;

  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectWebSocket();
  }, delayMs);

  // Backup MV3 alarm in case service worker suspends during longer backoff.
  if (delayMs >= 8000 && chrome.alarms) {
    chrome.alarms.create(RECONNECT_ALARM, {
      delayInMinutes: Math.max(0.5, delayMs / 60000),
    });
  }
}

function disconnectWebSocket(isManual = true) {
  manualDisconnect = isManual;
  clearTimers();
  if (chrome.alarms) {
    chrome.alarms.clear(RECONNECT_ALARM).catch(() => {});
  }
  if (ws) {
    const oldWs = ws;
    ws = null;
    try {
      oldWs.onopen = null;
      oldWs.onmessage = null;
      oldWs.onerror = null;
      oldWs.onclose = null;
      if (oldWs.readyState === WebSocket.OPEN || oldWs.readyState === WebSocket.CONNECTING) {
        oldWs.close(1000, 'Client disconnect');
      }
    } catch {
      // Ignore close errors.
    }
  }
  connectionStatus = 'disconnected';
  if (isManual) {
    lastError = '';
  }
  notifyPopupStatus();
}

function connectWebSocket() {
  if (ws && (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)) {
    return;
  }

  manualDisconnect = false;
  clearTimers();

  let wsUrl;
  try {
    wsUrl = buildExtensionWsUrl(settings.serverUrl, settings.token);
  } catch (err) {
    connectionStatus = 'error';
    lastError = `服务端地址无效: ${err.message}`;
    notifyPopupStatus();
    return;
  }

  connectionStatus = 'connecting';
  lastError = '';
  notifyPopupStatus();

  let socket;
  try {
    socket = new WebSocket(wsUrl);
  } catch (err) {
    connectionStatus = 'error';
    lastError = `无法建立连接: ${err.message}`;
    notifyPopupStatus();
    scheduleReconnect();
    return;
  }

  ws = socket;

  socket.onopen = () => {
    if (ws !== socket) return;
    reconnectAttempt = 0;
    connectionStatus = 'connected';
    lastError = '';
    lastConnectedAt = Date.now();
    lastPushedStateJson = '';

    wsSend({
      type: 'extension_hello',
      browser: 'chromium',
      version: EXTENSION_VERSION,
    });

    startActiveTimers();
    notifyPopupStatus();
    // Discover already-open video tabs immediately and push fresh state.
    probeAllTabs();
  };

  socket.onmessage = (event) => {
    if (ws !== socket) return;
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (!msg || typeof msg !== 'object') return;

    if (msg.type === 'pong') {
      return;
    }
    if (msg.type === 'extension_command') {
      handleExtensionCommand(msg);
    }
  };

  socket.onerror = () => {
    if (ws !== socket) return;
    if (connectionStatus !== 'auth_error') {
      lastError = '无法连接到 PC 端 LANzapper 服务';
    }
  };

  socket.onclose = (event) => {
    if (ws !== socket) return;
    ws = null;
    clearTimers();

    if (event.code === WS_CLOSE_UNAUTHORIZED) {
      connectionStatus = 'auth_error';
      lastError = '鉴权失败 (4401)：请检查 PIN 码或 Token';
      notifyPopupStatus();
      return;
    }

    if (manualDisconnect) {
      connectionStatus = 'disconnected';
      notifyPopupStatus();
      return;
    }

    connectionStatus = 'disconnected';
    if (!lastError) {
      lastError = event.reason || `连接已断开 (code ${event.code})`;
    }
    notifyPopupStatus();
    scheduleReconnect();
  };
}

function sendCommandResult(requestId, ok, data, error) {
  wsSend({
    type: 'extension_result',
    requestId,
    ok: Boolean(ok),
    data: data && typeof data === 'object' ? data : {},
    error: error ? String(error) : null,
  });
}

async function captureTabFallback(tabId) {
  const tab = await chrome.tabs.get(tabId);
  if (!tab || typeof tab.windowId !== 'number') {
    throw new Error('找不到目标浏览器标签页');
  }
  const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: 'png' });
  if (!dataUrl || !dataUrl.startsWith('data:image/')) {
    throw new Error('标签页截图失败');
  }
  return dataUrl;
}

async function handleExtensionCommand(msg) {
  const requestId = msg.requestId ?? null;
  const action = String(msg.action || '').trim();
  const payload = msg.payload && typeof msg.payload === 'object' ? msg.payload : {};

  try {
    if (action === 'get_state') {
      let best = selectBestVideoTab();
      if (!best) {
        await probeAllTabs();
        best = selectBestVideoTab();
      } else {
        await queryTabState(best.tabId);
        best = selectBestVideoTab();
      }
      const statePayload = best
        ? normalizeStatePayload(best.state, best.tabId)
        : makeEmptyStatePayload();
      pushCurrentState(true);
      sendCommandResult(requestId, true, statePayload, null);
      return;
    }

    let best = selectBestVideoTab();
    if (!best) {
      await probeAllTabs();
      best = selectBestVideoTab();
    }
    if (!best) {
      sendCommandResult(requestId, false, {}, '当前浏览器中没有检测到可控制的网页视频');
      return;
    }

    let result;
    try {
      result = await chrome.tabs.sendMessage(best.tabId, {
        type: 'content_command',
        action,
        payload,
      });
    } catch (err) {
      // Tab may have reloaded or closed; clean up and re-probe once.
      videoTabs.delete(best.tabId);
      await probeAllTabs();
      const retryBest = selectBestVideoTab();
      if (!retryBest) {
        sendCommandResult(requestId, false, {}, `目标标签页通信失败: ${err.message}`);
        return;
      }
      best = retryBest;
      result = await chrome.tabs.sendMessage(best.tabId, {
        type: 'content_command',
        action,
        payload,
      });
    }

    if (action === 'screenshot') {
      if (result && result.ok && result.data && result.data.dataUrl) {
        sendCommandResult(requestId, true, { dataUrl: result.data.dataUrl }, null);
        return;
      }
      // CORS tainted canvas or DRM fallback -> chrome.tabs.captureVisibleTab
      try {
        const dataUrl = await captureTabFallback(best.tabId);
        sendCommandResult(requestId, true, { dataUrl, fallback: 'captureVisibleTab' }, null);
      } catch (captureErr) {
        const reason = result?.error || captureErr.message || '截图失败';
        sendCommandResult(requestId, false, {}, reason);
      }
      return;
    }

    if (result && result.state) {
      upsertTabState(best.tabId, best.windowId, result.state, Boolean(result.state.connected));
      pushCurrentState(true);
    }

    if (result && result.ok) {
      sendCommandResult(requestId, true, result.data || {}, null);
    } else {
      sendCommandResult(requestId, false, result?.data || {}, result?.error || `指令 ${action} 执行失败`);
    }
  } catch (err) {
    sendCommandResult(requestId, false, {}, err?.message || String(err));
  }
}

async function verifyPinAndConnect(serverUrl, pin) {
  const base = normalizeServerHttpUrl(serverUrl);
  const cleanPin = String(pin || '').trim();
  if (!cleanPin) {
    throw new Error('请输入 4 位 PIN 码');
  }
  const resp = await fetch(`${base}/api/auth/verify`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ pin: cleanPin }),
  });

  let body = {};
  try {
    body = await resp.json();
  } catch {
    body = {};
  }

  if (!resp.ok || !body.ok) {
    throw new Error(body.detail || body.error || `PIN 校验失败 (${resp.status})`);
  }

  const verifiedToken = typeof body.token === 'string' ? body.token.trim() : '';
  await saveSettings({
    serverUrl: base,
    token: verifiedToken,
    autoConnect: true,
  });
  disconnectWebSocket(false);
  connectWebSocket();
  return { token: verifiedToken, serverUrl: base };
}

function ensureKeepaliveAlarm() {
  if (!chrome.alarms) return;
  chrome.alarms.create(KEEPALIVE_ALARM, {
    periodInMinutes: 0.5,
  });
}

async function initialize() {
  if (!initPromise) {
    initPromise = (async () => {
      await loadSettings();
      ensureKeepaliveAlarm();
      try {
        const [active] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
        if (active && typeof active.id === 'number') {
          activeTabId = active.id;
        }
      } catch {
        // Ignore query error.
      }
      if (settings.autoConnect && !manualDisconnect) {
        connectWebSocket();
      } else {
        updateBadge();
      }
    })();
  }
  return initPromise;
}

// ---------------------------------------------------------------------------
// Chrome Extension Event Listeners
// ---------------------------------------------------------------------------

chrome.runtime.onInstalled.addListener(() => {
  ensureKeepaliveAlarm();
  initialize().then(() => {
    if (settings.autoConnect) connectWebSocket();
  });
});

chrome.runtime.onStartup.addListener(() => {
  ensureKeepaliveAlarm();
  initialize().then(() => {
    if (settings.autoConnect) connectWebSocket();
  });
});

chrome.alarms.onAlarm.addListener(async (alarm) => {
  await initialize();
  if (alarm.name === KEEPALIVE_ALARM) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      wsSend({ type: 'ping', ts: Date.now() });
    } else if (settings.autoConnect && !manualDisconnect && connectionStatus !== 'auth_error') {
      connectWebSocket();
    }
  } else if (alarm.name === RECONNECT_ALARM) {
    if (settings.autoConnect && !manualDisconnect && connectionStatus !== 'auth_error') {
      connectWebSocket();
    }
  }
});

chrome.tabs.onActivated.addListener(async (activeInfo) => {
  activeTabId = activeInfo.tabId;
  const rec = videoTabs.get(activeInfo.tabId);
  if (rec) {
    rec.lastActiveAt = Date.now();
    pushCurrentState(true);
    notifyPopupStatus();
  } else {
    const tab = await chrome.tabs.get(activeInfo.tabId).catch(() => null);
    if (tab && isWebUrl(tab.url)) {
      await queryTabState(activeInfo.tabId);
    }
  }
});

chrome.tabs.onRemoved.addListener((tabId) => {
  const removed = videoTabs.delete(tabId);
  if (preferredTabId === tabId) {
    preferredTabId = null;
    chrome.storage.local.remove('preferredTabId').catch(() => {});
  }
  if (removed || lastBoundTabId === tabId) {
    pushCurrentState(true);
    notifyPopupStatus();
  }
});

chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
  if (changeInfo.status === 'loading' && changeInfo.url && !isWebUrl(changeInfo.url)) {
    if (videoTabs.delete(tabId)) {
      pushCurrentState(true);
      notifyPopupStatus();
    }
  } else if (changeInfo.status === 'complete' && tab && isWebUrl(tab.url)) {
    queryTabState(tabId);
  }
});

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (!message || typeof message !== 'object') {
    return false;
  }

  // Content script state push
  if (message.type === 'content_state') {
    const tabId = sender?.tab?.id;
    const windowId = sender?.tab?.windowId ?? null;
    if (typeof tabId === 'number') {
      initialize().then(() => {
        upsertTabState(tabId, windowId, message.state, Boolean(message.hasVideo));
      });
    }
    return false;
  }

  // Popup RPC handlers
  (async () => {
    await initialize();

    switch (message.type) {
      case 'popup_get_status': {
        sendResponse({ ok: true, data: getStatusSnapshot() });
        break;
      }
      case 'popup_save_config': {
        const next = await saveSettings(message.payload || {});
        if (next.autoConnect) {
          disconnectWebSocket(false);
          connectWebSocket();
        } else {
          disconnectWebSocket(true);
        }
        sendResponse({ ok: true, data: getStatusSnapshot() });
        break;
      }
      case 'popup_verify_pin': {
        try {
          const res = await verifyPinAndConnect(message.payload?.serverUrl, message.payload?.pin);
          sendResponse({ ok: true, data: { ...res, status: getStatusSnapshot() } });
        } catch (err) {
          sendResponse({ ok: false, error: err?.message || 'PIN 验证失败' });
        }
        break;
      }
      case 'popup_connect': {
        if (message.payload) {
          await saveSettings(message.payload);
        }
        disconnectWebSocket(false);
        connectWebSocket();
        sendResponse({ ok: true, data: getStatusSnapshot() });
        break;
      }
      case 'popup_disconnect': {
        disconnectWebSocket(true);
        sendResponse({ ok: true, data: getStatusSnapshot() });
        break;
      }
      case 'popup_probe_tabs': {
        await probeAllTabs();
        sendResponse({ ok: true, data: getStatusSnapshot() });
        break;
      }
      case 'popup_select_tab': {
        const nextId = message.payload?.tabId;
        preferredTabId = typeof nextId === 'number' ? nextId : null;
        if (preferredTabId !== null) {
          await chrome.storage.local.set({ preferredTabId });
        } else {
          await chrome.storage.local.remove('preferredTabId');
        }
        pushCurrentState(true);
        notifyPopupStatus();
        sendResponse({ ok: true, data: getStatusSnapshot() });
        break;
      }
      default:
        sendResponse({ ok: false, error: `Unknown message type: ${message.type}` });
    }
  })().catch((err) => {
    sendResponse({ ok: false, error: err?.message || String(err) });
  });

  return true;
});

// Boot service worker immediately.
initialize();
