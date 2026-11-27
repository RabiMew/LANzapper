/* global chrome */
/**
 * LANzapper Browser Bridge - Popup UI Controller
 */

'use strict';

const SITE_LABELS = {
  bilibili: 'Bilibili',
  youtube: 'YouTube',
  netflix: 'Netflix',
  jellyfin: 'Jellyfin',
  generic: 'HTML5 视频',
};

const STATUS_LABELS = {
  connected: '已连接',
  connecting: '连接中...',
  auth_error: '鉴权失败',
  error: '连接错误',
  disconnected: '未连接',
};

const els = {
  statusBadge: document.getElementById('statusBadge'),
  statusText: document.getElementById('statusText'),
  alertBanner: document.getElementById('alertBanner'),
  scanBtn: document.getElementById('scanBtn'),
  videoEmpty: document.getElementById('videoEmpty'),
  videoInfo: document.getElementById('videoInfo'),
  siteBadge: document.getElementById('siteBadge'),
  playStateBadge: document.getElementById('playStateBadge'),
  speedBadge: document.getElementById('speedBadge'),
  videoTitle: document.getElementById('videoTitle'),
  progressFill: document.getElementById('progressFill'),
  timeLabel: document.getElementById('timeLabel'),
  volumeLabel: document.getElementById('volumeLabel'),
  tabSelectorRow: document.getElementById('tabSelectorRow'),
  tabSelect: document.getElementById('tabSelect'),
  serverUrlInput: document.getElementById('serverUrlInput'),
  modePinBtn: document.getElementById('modePinBtn'),
  modeTokenBtn: document.getElementById('modeTokenBtn'),
  pinPanel: document.getElementById('pinPanel'),
  tokenPanel: document.getElementById('tokenPanel'),
  pinInput: document.getElementById('pinInput'),
  verifyPinBtn: document.getElementById('verifyPinBtn'),
  tokenInput: document.getElementById('tokenInput'),
  toggleTokenVisBtn: document.getElementById('toggleTokenVisBtn'),
  autoConnectToggle: document.getElementById('autoConnectToggle'),
  saveConnectBtn: document.getElementById('saveConnectBtn'),
  disconnectBtn: document.getElementById('disconnectBtn'),
  tokenHint: document.getElementById('tokenHint'),
};

let authMode = 'pin';
let formHydrated = false;
let toastTimeout = null;

function formatTime(sec) {
  const safe = Number.isFinite(sec) && sec > 0 ? Math.floor(sec) : 0;
  const h = Math.floor(safe / 3600);
  const m = Math.floor((safe % 3600) / 60);
  const s = safe % 60;
  const pad = (n) => String(n).padStart(2, '0');
  return h > 0 ? `${h}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

function showAlert(message, kind = 'error', autoHideMs = 0) {
  if (toastTimeout !== null) {
    clearTimeout(toastTimeout);
    toastTimeout = null;
  }
  if (!message) {
    els.alertBanner.classList.add('hidden');
    els.alertBanner.textContent = '';
    return;
  }
  els.alertBanner.textContent = message;
  els.alertBanner.classList.remove('hidden', 'is-error', 'is-success');
  els.alertBanner.classList.add(kind === 'success' ? 'is-success' : 'is-error');
  if (autoHideMs > 0) {
    toastTimeout = setTimeout(() => {
      els.alertBanner.classList.add('hidden');
      toastTimeout = null;
    }, autoHideMs);
  }
}

function setAuthMode(mode) {
  authMode = mode === 'token' ? 'token' : 'pin';
  const isPin = authMode === 'pin';
  els.modePinBtn.classList.toggle('active', isPin);
  els.modePinBtn.setAttribute('aria-selected', String(isPin));
  els.modeTokenBtn.classList.toggle('active', !isPin);
  els.modeTokenBtn.setAttribute('aria-selected', String(!isPin));
  els.pinPanel.classList.toggle('hidden', !isPin);
  els.tokenPanel.classList.toggle('hidden', isPin);
}

function maskToken(token) {
  const clean = String(token || '').trim();
  if (!clean) return '未保存 Token';
  if (clean.length <= 4) return `Token: ${clean}`;
  return `Token: ${clean.slice(0, 2)}***${clean.slice(-2)}`;
}

function renderStatus(snapshot) {
  if (!snapshot) return;

  const status = snapshot.status || 'disconnected';
  els.statusBadge.className = `status-badge status-${status}`;
  els.statusText.textContent = STATUS_LABELS[status] || status;

  if (snapshot.lastError && status !== 'connected') {
    showAlert(snapshot.lastError, 'error');
  } else if (status === 'connected' && els.alertBanner.classList.contains('is-error')) {
    showAlert('');
  }

  if (!formHydrated) {
    els.serverUrlInput.value = snapshot.serverUrl || 'http://127.0.0.1:8765';
    els.tokenInput.value = snapshot.token || '';
    els.autoConnectToggle.checked = Boolean(snapshot.autoConnect);
    if (snapshot.token) {
      setAuthMode('token');
    }
    formHydrated = true;
  } else {
    els.autoConnectToggle.checked = Boolean(snapshot.autoConnect);
  }

  els.tokenHint.textContent = maskToken(snapshot.token);
  els.disconnectBtn.disabled = status === 'disconnected';

  // Render active bound video card
  const video = snapshot.activeVideo;
  if (video && video.connected) {
    els.videoEmpty.classList.add('hidden');
    els.videoInfo.classList.remove('hidden');

    els.siteBadge.textContent = SITE_LABELS[video.site] || video.site || 'HTML5 视频';
    els.playStateBadge.textContent = video.paused ? '已暂停' : '播放中';
    els.playStateBadge.classList.toggle('paused', Boolean(video.paused));
    els.speedBadge.textContent = `${Number(video.speed || 1).toFixed(2).replace(/\.00$/, '.0').replace(/(\.\d)0$/, '$1')}x`;

    const title = video.title || video.url || '未命名视频';
    els.videoTitle.textContent = title;
    els.videoTitle.title = title;

    const pct = video.duration > 0 ? Math.min(100, Math.max(0, (video.position / video.duration) * 100)) : 0;
    els.progressFill.style.width = `${pct.toFixed(1)}%`;
    els.timeLabel.textContent = `${formatTime(video.position)} / ${formatTime(video.duration)}`;
    els.volumeLabel.textContent = video.muted ? '已静音' : `音量 ${video.volume}%`;
  } else {
    els.videoEmpty.classList.remove('hidden');
    els.videoInfo.classList.add('hidden');
  }

  // Render tab switcher when multiple video tabs are detected
  const tabs = Array.isArray(snapshot.videoTabs) ? snapshot.videoTabs : [];
  if (tabs.length > 1) {
    els.tabSelectorRow.classList.remove('hidden');
    const currentValue = snapshot.preferredTabId !== null ? String(snapshot.preferredTabId) : 'auto';
    els.tabSelect.innerHTML = '';

    const autoOpt = document.createElement('option');
    autoOpt.value = 'auto';
    autoOpt.textContent = '自动选择（优先正在播放）';
    els.tabSelect.appendChild(autoOpt);

    for (const item of tabs) {
      const opt = document.createElement('option');
      opt.value = String(item.tabId);
      const siteTag = SITE_LABELS[item.site] || item.site;
      const playTag = item.paused ? '⏸' : '▶';
      const shortTitle = (item.title || `Tab #${item.tabId}`).slice(0, 26);
      opt.textContent = `${playTag} [${siteTag}] ${shortTitle}`;
      els.tabSelect.appendChild(opt);
    }
    els.tabSelect.value = currentValue;
  } else {
    els.tabSelectorRow.classList.add('hidden');
  }
}

async function sendBgMessage(type, payload) {
  return chrome.runtime.sendMessage({ type, payload });
}

async function refreshStatus() {
  try {
    const res = await sendBgMessage('popup_get_status');
    if (res && res.ok) {
      renderStatus(res.data);
    }
  } catch (err) {
    showAlert(`无法连接后台服务: ${err?.message || String(err)}`, 'error');
  }
}

// ---------------------------------------------------------------------------
// Event Handlers
// ---------------------------------------------------------------------------

els.modePinBtn.addEventListener('click', () => setAuthMode('pin'));
els.modeTokenBtn.addEventListener('click', () => setAuthMode('token'));

els.toggleTokenVisBtn.addEventListener('click', () => {
  const isPassword = els.tokenInput.type === 'password';
  els.tokenInput.type = isPassword ? 'text' : 'password';
  els.toggleTokenVisBtn.textContent = isPassword ? '隐藏' : '显示';
});

els.verifyPinBtn.addEventListener('click', async () => {
  const serverUrl = els.serverUrlInput.value.trim() || 'http://127.0.0.1:8765';
  const pin = els.pinInput.value.trim();
  if (!pin) {
    showAlert('请输入 PC 端显示的 4 位 PIN 码', 'error');
    els.pinInput.focus();
    return;
  }

  els.verifyPinBtn.disabled = true;
  els.verifyPinBtn.textContent = '验证中...';
  try {
    const res = await sendBgMessage('popup_verify_pin', { serverUrl, pin });
    if (!res || !res.ok) {
      showAlert(res?.error || 'PIN 验证失败', 'error');
      return;
    }
    els.tokenInput.value = res.data.token || '';
    els.pinInput.value = '';
    showAlert('PIN 验证成功，正在建立桥接...', 'success', 2600);
    if (res.data.status) {
      renderStatus(res.data.status);
    }
  } catch (err) {
    showAlert(err?.message || '请求服务端失败', 'error');
  } finally {
    els.verifyPinBtn.disabled = false;
    els.verifyPinBtn.textContent = '验证并连接';
  }
});

els.pinInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    els.verifyPinBtn.click();
  }
});

els.saveConnectBtn.addEventListener('click', async () => {
  const serverUrl = els.serverUrlInput.value.trim() || 'http://127.0.0.1:8765';
  const token = els.tokenInput.value.trim();
  const autoConnect = els.autoConnectToggle.checked;

  els.saveConnectBtn.disabled = true;
  try {
    const res = await sendBgMessage('popup_connect', {
      serverUrl,
      token,
      autoConnect,
    });
    if (res && res.ok) {
      renderStatus(res.data);
      showAlert('配置已保存，正在连接...', 'success', 2000);
    } else {
      showAlert(res?.error || '保存配置失败', 'error');
    }
  } catch (err) {
    showAlert(err?.message || '保存配置失败', 'error');
  } finally {
    els.saveConnectBtn.disabled = false;
  }
});

els.disconnectBtn.addEventListener('click', async () => {
  const res = await sendBgMessage('popup_disconnect');
  if (res && res.ok) {
    renderStatus(res.data);
  }
});

els.autoConnectToggle.addEventListener('change', async () => {
  const res = await sendBgMessage('popup_save_config', {
    serverUrl: els.serverUrlInput.value.trim() || 'http://127.0.0.1:8765',
    token: els.tokenInput.value.trim(),
    autoConnect: els.autoConnectToggle.checked,
  });
  if (res && res.ok) {
    renderStatus(res.data);
  }
});

els.scanBtn.addEventListener('click', async () => {
  els.scanBtn.disabled = true;
  els.scanBtn.textContent = '扫描中';
  try {
    const res = await sendBgMessage('popup_probe_tabs');
    if (res && res.ok) {
      renderStatus(res.data);
    }
  } finally {
    els.scanBtn.disabled = false;
    els.scanBtn.textContent = '扫描';
  }
});

els.tabSelect.addEventListener('change', async () => {
  const val = els.tabSelect.value;
  const tabId = val === 'auto' ? null : Number(val);
  const res = await sendBgMessage('popup_select_tab', { tabId });
  if (res && res.ok) {
    renderStatus(res.data);
  }
});

chrome.runtime.onMessage.addListener((message) => {
  if (message && message.type === 'status_updated' && message.payload) {
    renderStatus(message.payload);
  }
});

// Initialize popup UI.
refreshStatus();
sendBgMessage('popup_probe_tabs').then((res) => {
  if (res && res.ok) renderStatus(res.data);
}).catch(() => {});
