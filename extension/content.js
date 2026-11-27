/* global chrome */
/**
 * LANzapper Browser Bridge - Webpage Video Content Script
 *
 * Locates the primary HTML5 `<video>` (including inside open Shadow DOM and
 * same-origin iframes), observes playback events, cleans site titles for mobile
 * display, and executes site-aware remote control commands for Bilibili,
 * YouTube, Netflix, Jellyfin/Emby, and generic HTML5 video players.
 */

'use strict';

(() => {
  if (window.__LANZAPPER_CONTENT_LOADED__) {
    return;
  }
  window.__LANZAPPER_CONTENT_LOADED__ = true;

  const VIDEO_EVENTS = [
    'play',
    'pause',
    'ended',
    'seeking',
    'seeked',
    'timeupdate',
    'volumechange',
    'ratechange',
    'durationchange',
    'loadedmetadata',
    'loadeddata',
    'playing',
    'waiting',
    'emptied',
  ];

  const IMMEDIATE_EVENTS = new Set([
    'play',
    'pause',
    'ended',
    'seeked',
    'volumechange',
    'ratechange',
    'durationchange',
    'loadedmetadata',
    'playing',
    'emptied',
  ]);

  const MAX_SCREENSHOT_DIMENSION = 1920;

  let currentVideo = null;
  let lastReportedKey = '';
  let lastReportTs = 0;
  let debounceTimer = null;
  let mutationTimer = null;
  const subDelayMap = new WeakMap();

  function clamp(num, min, max) {
    return Math.min(max, Math.max(min, num));
  }

  // -------------------------------------------------------------------------
  // Site Detection & Title Cleaning
  // -------------------------------------------------------------------------

  function detectSite() {
    const host = (window.location.hostname || '').toLowerCase();
    if (/(^|\.)bilibili\.com$|(^|\.)b23\.tv$/.test(host)) {
      return 'bilibili';
    }
    if (/(^|\.)youtube\.com$|(^|\.)youtu\.be$|(^|\.)youtube-nocookie\.com$/.test(host)) {
      return 'youtube';
    }
    if (/(^|\.)netflix\.com$/.test(host)) {
      return 'netflix';
    }
    if (
      host.includes('jellyfin') ||
      host.includes('emby') ||
      document.querySelector(
        'meta[name="application-name"][content*="Jellyfin" i], meta[name="application-name"][content*="Emby" i], #videoOsdPage, .videoPlayerContainer .osdTitle',
      )
    ) {
      return 'jellyfin';
    }
    return 'generic';
  }

  function queryFirstText(selectors) {
    for (const sel of selectors) {
      try {
        const el = document.querySelector(sel);
        if (el) {
          const txt = (el.textContent || '').replace(/\s+/g, ' ').trim();
          if (txt) return txt;
        }
      } catch {
        // Ignore invalid selector edge cases.
      }
    }
    return '';
  }

  function cleanTitle(site) {
    let domTitle = '';
    if (site === 'bilibili') {
      domTitle = queryFirstText([
        'h1.video-title',
        '.video-info-title-inner h1',
        '[class*="mediainfo_mediaTitle"]',
        '.media-title',
      ]);
    } else if (site === 'youtube') {
      if (window.location.pathname.startsWith('/watch') || window.location.pathname.startsWith('/shorts')) {
        domTitle = queryFirstText([
          'ytd-watch-metadata h1 yt-formatted-string',
          '#title h1 yt-formatted-string',
          'h1.ytd-video-primary-info-renderer',
        ]);
      }
    } else if (site === 'netflix') {
      domTitle = queryFirstText(['[data-uia="video-title"]']);
    } else if (site === 'jellyfin') {
      domTitle = queryFirstText(['.videoOsdTitle', '.osdTitle', '.videoPlayerContainer .pageTitle']);
    }

    if (domTitle) {
      return domTitle;
    }

    let raw = String(document.title || '').replace(/\s+/g, ' ').trim();
    if (!raw) {
      return window.location.hostname || '网页视频';
    }

    if (site === 'bilibili') {
      raw = raw
        .replace(/_哔哩哔哩_bilibili$/i, '')
        .replace(/[_－-]\s*(?:番剧|电影|电视剧|纪录片|国创|综艺|全集|高清正版在线观看).*$/i, '')
        .replace(/[_－-]\s*(?:哔哩哔哩|bilibili).*$/i, '')
        .trim();
    } else if (site === 'youtube') {
      raw = raw
        .replace(/^\(\d+\)\s*/, '')
        .replace(/\s*[-–—]\s*YouTube(?:\s+Music)?$/i, '')
        .trim();
    } else if (site === 'netflix') {
      raw = raw
        .replace(/^\s*Netflix\s*[-–—:|]\s*/i, '')
        .replace(/\s*[-–—|]\s*Netflix$/i, '')
        .trim();
    } else if (site === 'jellyfin') {
      raw = raw.replace(/\s*[-–—|]\s*(?:Jellyfin|Emby)$/i, '').trim();
    }

    return raw || window.location.hostname || '网页视频';
  }

  // -------------------------------------------------------------------------
  // Primary <video> Discovery (including open Shadow DOM & same-origin iframes)
  // -------------------------------------------------------------------------

  function collectVideosFromRoot(root, out, visited) {
    if (!root || visited.has(root)) return;
    visited.add(root);

    let elements;
    try {
      elements = root.querySelectorAll('video, bwp-video, iframe, *');
    } catch {
      return;
    }

    for (const el of elements) {
      const tag = el.tagName ? el.tagName.toLowerCase() : '';
      if (tag === 'video') {
        out.push(el);
      } else if (tag === 'bwp-video' && typeof el.play === 'function' && typeof el.pause === 'function') {
        out.push(el);
      } else if (tag === 'iframe') {
        try {
          if (el.contentDocument) {
            collectVideosFromRoot(el.contentDocument, out, visited);
          }
        } catch {
          // Cross-origin iframe; ignore safely.
        }
      }
      if (el.shadowRoot) {
        collectVideosFromRoot(el.shadowRoot, out, visited);
      }
    }
  }

  function scoreVideo(video) {
    if (!video || !video.isConnected) return -1;

    const hasSource = Boolean(
      video.currentSrc ||
        video.src ||
        video.srcObject ||
        (video.readyState && video.readyState > 0) ||
        (typeof video.querySelector === 'function' && video.querySelector('source')),
    );

    let rect = { width: 0, height: 0 };
    try {
      rect = video.getBoundingClientRect();
    } catch {
      // Ignore rect failures.
    }
    const area = Math.max(0, rect.width) * Math.max(0, rect.height);

    let visible = true;
    try {
      const style = window.getComputedStyle(video);
      if (style.display === 'none' || style.visibility === 'hidden' || Number(style.opacity) === 0) {
        visible = false;
      }
    } catch {
      // Ignore computed style failure across realms.
    }

    if (!hasSource && area === 0) {
      return -1;
    }

    let score = 0;
    const isPlaying = !video.paused && !video.ended && (video.readyState || 0) >= 2;
    if (isPlaying) score += 100000;
    if (!video.muted && (video.volume ?? 1) > 0) score += 10000;
    if (Number.isFinite(video.duration) && video.duration > 5) score += 5000;
    if ((video.readyState || 0) >= 2) score += 2500;
    else if ((video.readyState || 0) >= 1) score += 800;

    if ((video.videoWidth || 0) > 0 && (video.videoHeight || 0) > 0) {
      score += 1500;
    }
    if (visible && area > 0) {
      score += 1000 + Math.min(area, 2500000) / 100;
    } else if (!visible && !isPlaying) {
      score -= 2000;
    }

    return score;
  }

  function findPrimaryVideo() {
    const videos = [];
    collectVideosFromRoot(document, videos, new Set());
    if (videos.length === 0) return null;

    let best = null;
    let bestScore = -1;
    for (const v of videos) {
      const s = scoreVideo(v);
      if (s > bestScore) {
        bestScore = s;
        best = v;
      }
    }
    return bestScore >= 0 ? best : null;
  }

  // -------------------------------------------------------------------------
  // State Extraction
  // -------------------------------------------------------------------------

  function isFullscreenActive(site) {
    if (document.fullscreenElement || document.webkitFullscreenElement) {
      return true;
    }
    if (site === 'bilibili') {
      const container = document.querySelector('.bpx-player-container');
      if (container && container.getAttribute('data-screen') === 'full') {
        return true;
      }
    }
    return false;
  }

  function getSubtitleTrackList(video) {
    if (!video || !video.textTracks) return [];
    const list = [];
    for (let i = 0; i < video.textTracks.length; i += 1) {
      const track = video.textTracks[i];
      const kind = (track.kind || '').toLowerCase();
      if (kind && kind !== 'subtitles' && kind !== 'captions') {
        continue;
      }
      list.push(track);
    }
    return list;
  }

  function extractSubtitles(video) {
    const tracks = getSubtitleTrackList(video);
    return tracks.map((track, idx) => ({
      id: idx,
      title: track.label || track.language || `字幕 #${idx + 1}`,
      lang: track.language || '',
      selected: track.mode === 'showing',
    }));
  }

  function extractAudioTracks(video) {
    if (!video || !video.audioTracks || typeof video.audioTracks.length !== 'number') {
      return [];
    }
    const out = [];
    for (let i = 0; i < video.audioTracks.length; i += 1) {
      const track = video.audioTracks[i];
      out.push({
        id: i,
        title: track.label || track.language || `音轨 #${i + 1}`,
        lang: track.language || '',
        selected: Boolean(track.enabled),
      });
    }
    return out;
  }

  function buildStatePayload(video) {
    const site = detectSite();
    if (!video) {
      return {
        connected: false,
        url: window.location.href,
        site,
        title: cleanTitle(site),
        paused: true,
        position: 0,
        duration: 0,
        volume: 100,
        muted: false,
        fullscreen: isFullscreenActive(site),
        speed: 1.0,
        subtitles: [],
        audioTracks: [],
      };
    }

    const pos = Number.isFinite(video.currentTime) && video.currentTime >= 0 ? video.currentTime : 0;
    const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
    const vol = Number.isFinite(video.volume) ? Math.round(clamp(video.volume, 0, 1) * 100) : 100;
    const speed =
      Number.isFinite(video.playbackRate) && video.playbackRate > 0 ? video.playbackRate : 1.0;

    return {
      connected: true,
      url: window.location.href,
      site,
      title: cleanTitle(site),
      paused: Boolean(video.paused || video.ended),
      position: Number(pos.toFixed(2)),
      duration: Number(dur.toFixed(2)),
      volume: vol,
      muted: Boolean(video.muted),
      fullscreen: isFullscreenActive(site),
      speed: Number(speed.toFixed(2)),
      subtitles: extractSubtitles(video),
      audioTracks: extractAudioTracks(video),
    };
  }

  function pushStateToBackground(force = false) {
    const video = ensureVideoBinding();
    const hasVideo = Boolean(video);
    const state = buildStatePayload(video);

    const now = Date.now();
    const key = JSON.stringify({
      ...state,
      // Round position to integer seconds for deduplication on non-forced updates.
      position: force ? state.position : Math.floor(state.position),
    });

    if (!force && key === lastReportedKey && now - lastReportTs < 950) {
      return;
    }

    lastReportedKey = key;
    lastReportTs = now;

    try {
      chrome.runtime
        .sendMessage({
          type: 'content_state',
          hasVideo,
          state,
        })
        .catch(() => {
          // Service worker may be waking or extension reloaded.
        });
    } catch {
      // Extension context invalidated after reload; ignore cleanly.
    }
  }

  function scheduleReport(immediate) {
    if (immediate) {
      if (debounceTimer !== null) {
        clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      pushStateToBackground(true);
      return;
    }
    const now = Date.now();
    if (now - lastReportTs >= 950) {
      pushStateToBackground(false);
      return;
    }
    if (debounceTimer === null) {
      debounceTimer = setTimeout(() => {
        debounceTimer = null;
        pushStateToBackground(false);
      }, 250);
    }
  }

  // -------------------------------------------------------------------------
  // Video Event Binding
  // -------------------------------------------------------------------------

  function onVideoEvent(ev) {
    scheduleReport(IMMEDIATE_EVENTS.has(ev.type));
  }

  function onTextTrackChange() {
    scheduleReport(true);
  }

  function detachVideo(video) {
    if (!video) return;
    for (const evt of VIDEO_EVENTS) {
      try {
        video.removeEventListener(evt, onVideoEvent);
      } catch {
        // Ignore cross-realm cleanup errors.
      }
    }
    try {
      if (video.textTracks && typeof video.textTracks.removeEventListener === 'function') {
        video.textTracks.removeEventListener('change', onTextTrackChange);
        video.textTracks.removeEventListener('addtrack', onTextTrackChange);
        video.textTracks.removeEventListener('removetrack', onTextTrackChange);
      }
    } catch {
      // Ignore.
    }
  }

  function attachVideo(video) {
    if (!video) return;
    for (const evt of VIDEO_EVENTS) {
      try {
        video.addEventListener(evt, onVideoEvent, { passive: true });
      } catch {
        // Ignore.
      }
    }
    try {
      if (video.textTracks && typeof video.textTracks.addEventListener === 'function') {
        video.textTracks.addEventListener('change', onTextTrackChange);
        video.textTracks.addEventListener('addtrack', onTextTrackChange);
        video.textTracks.addEventListener('removetrack', onTextTrackChange);
      }
    } catch {
      // Ignore.
    }
  }

  function ensureVideoBinding() {
    const candidate = findPrimaryVideo();
    if (candidate !== currentVideo) {
      detachVideo(currentVideo);
      currentVideo = candidate;
      attachVideo(currentVideo);
    }
    return currentVideo;
  }

  // -------------------------------------------------------------------------
  // Site-Aware Action Helpers
  // -------------------------------------------------------------------------

  function clickFirstSelector(selectors) {
    for (const sel of selectors) {
      try {
        const el = document.querySelector(sel);
        if (el && typeof el.click === 'function') {
          const style = window.getComputedStyle(el);
          if (style.display === 'none' || style.visibility === 'hidden') {
            continue;
          }
          el.click();
          return sel;
        }
      } catch {
        // Ignore selector error.
      }
    }
    return null;
  }

  function findFullscreenContainer(video) {
    if (!video) return document.documentElement;
    const containerSelectors = [
      '.bpx-player-container',
      '.html5-video-player',
      '.watch-video--player-view',
      '.videoPlayerContainer',
      '.video-js',
      '.plyr',
      '.dplayer',
      '.art-video-player',
    ];
    for (const sel of containerSelectors) {
      try {
        const matched = video.closest ? video.closest(sel) : null;
        if (matched) return matched;
      } catch {
        // Ignore.
      }
    }
    return video.parentElement || video;
  }

  async function toggleFullscreen(video, site) {
    const siteSelectors = {
      bilibili: [
        '.bpx-player-ctrl-full',
        '.squirtle-video-fullscreen',
        '.bilibili-player-video-btn-fullscreen',
      ],
      youtube: ['.ytp-fullscreen-button'],
      netflix: [
        'button[data-uia="control-fullscreen-exit"]',
        'button[data-uia="control-fullscreen-enter"]',
        'button[aria-label*="Full screen" i]',
        'button[aria-label*="全屏"]',
      ],
      jellyfin: ['.btnFullscreen', 'button[title*="Fullscreen" i]', 'button[title*="全屏"]'],
    };

    const clicked = clickFirstSelector(siteSelectors[site] || []);
    if (clicked) {
      return { ok: true, data: { via: clicked } };
    }

    try {
      if (document.fullscreenElement || document.webkitFullscreenElement) {
        if (document.exitFullscreen) {
          await document.exitFullscreen();
        } else if (document.webkitExitFullscreen) {
          document.webkitExitFullscreen();
        }
        return { ok: true, data: { fullscreen: false } };
      }
      const target = findFullscreenContainer(video);
      if (target && target.requestFullscreen) {
        await target.requestFullscreen();
        return { ok: true, data: { fullscreen: true } };
      }
      if (video && video.webkitEnterFullscreen) {
        video.webkitEnterFullscreen();
        return { ok: true, data: { fullscreen: true } };
      }
      return { ok: false, error: '当前页面不支持全屏切换' };
    } catch (err) {
      return {
        ok: false,
        error: `全屏切换被浏览器限制: ${err?.message || String(err)}`,
      };
    }
  }

  function clickBilibiliAdjacentEpisode(direction) {
    const activeSelectors = [
      '.list-box li.on',
      '.video-pod__item.active',
      '[class*="epitem_epItem"][class*="cursor"]',
      '.ep-item.cursor',
      '.page-list .item.active',
    ];
    for (const sel of activeSelectors) {
      const active = document.querySelector(sel);
      if (!active) continue;
      const sibling = direction > 0 ? active.nextElementSibling : active.previousElementSibling;
      if (sibling) {
        const clickable = sibling.querySelector('a') || sibling;
        if (typeof clickable.click === 'function') {
          clickable.click();
          return sel;
        }
      }
    }
    return null;
  }

  function handleEpisodeNav(site, direction) {
    const isNext = direction > 0;
    if (site === 'bilibili') {
      const selectors = isNext
        ? ['.bpx-player-ctrl-next', '.squirtle-video-next', '.bilibili-player-video-btn-next']
        : ['.bpx-player-ctrl-prev', '.squirtle-video-prev', '.bilibili-player-video-btn-prev'];
      const clicked = clickFirstSelector(selectors) || clickBilibiliAdjacentEpisode(direction);
      if (clicked) return { ok: true, data: { via: clicked } };
      if (!isNext && window.history.length > 1) {
        window.history.back();
        return { ok: true, data: { via: 'history.back' } };
      }
      return { ok: false, error: isNext ? '未找到下一集按钮' : '未找到上一集按钮' };
    }

    if (site === 'youtube') {
      if (isNext) {
        const clicked = clickFirstSelector(['.ytp-next-button']);
        if (clicked) return { ok: true, data: { via: clicked } };
        return { ok: false, error: '未找到 YouTube 下一个视频按钮' };
      }
      const clicked = clickFirstSelector(['.ytp-prev-button']);
      if (clicked) return { ok: true, data: { via: clicked } };
      if (window.history.length > 1) {
        window.history.back();
        return { ok: true, data: { via: 'history.back' } };
      }
      return { ok: false, error: '没有可返回的上一个视频' };
    }

    if (site === 'netflix') {
      if (isNext) {
        const clicked = clickFirstSelector([
          '[data-uia="control-next"]',
          '[data-uia="next-episode-seamless-button"]',
          '[data-uia="next-episode-seamless-button-draining"]',
          'button[aria-label*="Next Episode" i]',
        ]);
        if (clicked) return { ok: true, data: { via: clicked } };
        return { ok: false, error: '未找到 Netflix 下一集按钮' };
      }
      if (window.history.length > 1) {
        window.history.back();
        return { ok: true, data: { via: 'history.back' } };
      }
      return { ok: false, error: 'Netflix 不支持返回上一集' };
    }

    if (site === 'jellyfin') {
      const clicked = clickFirstSelector(isNext ? ['.btnNextTrack'] : ['.btnPreviousTrack']);
      if (clicked) return { ok: true, data: { via: clicked } };
    }

    const genericSelectors = isNext
      ? ['button[aria-label*="Next" i]', 'button[title*="下一集"]', 'button[title*="下一个"]']
      : ['button[aria-label*="Previous" i]', 'button[title*="上一集"]', 'button[title*="上一个"]'];
    const genericClicked = clickFirstSelector(genericSelectors);
    if (genericClicked) {
      return { ok: true, data: { via: genericClicked } };
    }
    if (!isNext && window.history.length > 1) {
      window.history.back();
      return { ok: true, data: { via: 'history.back' } };
    }
    return { ok: false, error: isNext ? '当前页面未找到下一集入口' : '当前页面未找到上一集入口' };
  }

  function clickSiteSubtitleButton(site) {
    const map = {
      youtube: ['.ytp-subtitles-button'],
      bilibili: [
        '.bpx-player-ctrl-subtitle .bpx-player-ctrl-btn-icon',
        '.bpx-player-ctrl-subtitle',
        '.bilibili-player-video-btn-subtitle',
      ],
      jellyfin: ['.btnSubtitles'],
      netflix: ['[data-uia="control-audio-subtitle"]'],
    };
    return clickFirstSelector(map[site] || []);
  }

  function handleCycleSubtitle(video, site) {
    const tracks = getSubtitleTrackList(video);
    if (tracks.length > 0) {
      const currentIdx = tracks.findIndex((t) => t.mode === 'showing');
      const nextIdx = currentIdx === -1 ? 0 : currentIdx + 1 < tracks.length ? currentIdx + 1 : -1;
      tracks.forEach((t, idx) => {
        t.mode = idx === nextIdx ? 'showing' : 'disabled';
      });
      return {
        ok: true,
        data: {
          selectedId: nextIdx,
          subtitles: extractSubtitles(video),
        },
      };
    }

    const clicked = clickSiteSubtitleButton(site);
    if (clicked) {
      return { ok: true, data: { via: clicked } };
    }
    return { ok: false, error: '当前视频未提供可切换的字幕轨道' };
  }

  function handleSetSubtitle(video, site, payload) {
    const rawId = payload.id ?? payload.trackId ?? payload.index;
    const tracks = getSubtitleTrackList(video);
    if (tracks.length > 0) {
      const disableAll = rawId === null || rawId === undefined || rawId === 'off' || Number(rawId) < 0;
      const targetIdx = disableAll ? -1 : Number(rawId);
      tracks.forEach((t, idx) => {
        t.mode = !disableAll && idx === targetIdx ? 'showing' : 'disabled';
      });
      return {
        ok: true,
        data: {
          selectedId: targetIdx,
          subtitles: extractSubtitles(video),
        },
      };
    }

    const clicked = clickSiteSubtitleButton(site);
    if (clicked) {
      return { ok: true, data: { via: clicked } };
    }
    return { ok: false, error: '当前视频没有可用的原生字幕轨' };
  }

  function handleAdjustSubtitleDelay(video, payload) {
    const reset = Boolean(payload.reset);
    const prevDelay = subDelayMap.get(video) || 0;
    const requestedDelta = Number(payload.delta) || 0;
    const appliedDelta = reset ? -prevDelay : requestedDelta;
    const nextDelay = reset ? 0 : Number((prevDelay + requestedDelta).toFixed(3));

    const tracks = getSubtitleTrackList(video);
    let shiftedCues = 0;
    for (const track of tracks) {
      if (track.mode === 'showing' && track.cues) {
        for (let i = 0; i < track.cues.length; i += 1) {
          const cue = track.cues[i];
          try {
            cue.startTime = Math.max(0, cue.startTime + appliedDelta);
            cue.endTime = Math.max(cue.startTime + 0.05, cue.endTime + appliedDelta);
            shiftedCues += 1;
          } catch {
            // Read-only cue in some streams; ignore.
          }
        }
      }
    }
    subDelayMap.set(video, nextDelay);
    return { ok: true, data: { subDelay: nextDelay, shiftedCues } };
  }

  function handleCycleAudio(video, site) {
    if (video.audioTracks && video.audioTracks.length > 1) {
      let cur = -1;
      for (let i = 0; i < video.audioTracks.length; i += 1) {
        if (video.audioTracks[i].enabled) {
          cur = i;
          break;
        }
      }
      const next = (cur + 1) % video.audioTracks.length;
      for (let i = 0; i < video.audioTracks.length; i += 1) {
        video.audioTracks[i].enabled = i === next;
      }
      return { ok: true, data: { selectedId: next, audioTracks: extractAudioTracks(video) } };
    }
    if (site === 'jellyfin') {
      const clicked = clickFirstSelector(['.btnAudio']);
      if (clicked) return { ok: true, data: { via: clicked } };
    }
    return { ok: false, error: '当前网页视频未暴露多音轨切换接口' };
  }

  function handleSetAudio(video, payload) {
    const targetId = Number(payload.id ?? payload.trackId ?? -1);
    if (video.audioTracks && video.audioTracks.length > 0 && targetId >= 0 && targetId < video.audioTracks.length) {
      for (let i = 0; i < video.audioTracks.length; i += 1) {
        video.audioTracks[i].enabled = i === targetId;
      }
      return { ok: true, data: { selectedId: targetId, audioTracks: extractAudioTracks(video) } };
    }
    return { ok: false, error: '当前网页视频不支持指定音轨切换' };
  }

  function captureVideoFrame(video) {
    const vw = Number(video.videoWidth || 0);
    const vh = Number(video.videoHeight || 0);
    if (vw <= 0 || vh <= 0) {
      return { ok: false, corsFallback: true, error: '视频画面尚未就绪' };
    }

    let outW = vw;
    let outH = vh;
    if (outW > MAX_SCREENSHOT_DIMENSION || outH > MAX_SCREENSHOT_DIMENSION) {
      const scale = MAX_SCREENSHOT_DIMENSION / Math.max(outW, outH);
      outW = Math.max(1, Math.round(outW * scale));
      outH = Math.max(1, Math.round(outH * scale));
    }

    try {
      const canvas = document.createElement('canvas');
      canvas.width = outW;
      canvas.height = outH;
      const ctx = canvas.getContext('2d');
      if (!ctx) {
        return { ok: false, corsFallback: true, error: '无法初始化离屏画布' };
      }
      ctx.drawImage(video, 0, 0, outW, outH);
      const dataUrl = canvas.toDataURL('image/png');
      if (!dataUrl || dataUrl === 'data:,') {
        return { ok: false, corsFallback: true, error: '画布导出为空' };
      }
      return { ok: true, data: { dataUrl, width: outW, height: outH } };
    } catch (err) {
      return {
        ok: false,
        corsFallback: true,
        error: err?.message || '跨域视频画布受限，将尝试标签页截图',
      };
    }
  }

  // -------------------------------------------------------------------------
  // Command Dispatcher
  // -------------------------------------------------------------------------

  async function executeCommand(action, payload) {
    const video = ensureVideoBinding();
    const site = detectSite();
    if (!video) {
      return { ok: false, error: '当前页面未找到可控制的 <video> 元素', state: buildStatePayload(null) };
    }

    let outcome = { ok: true, data: {} };

    switch (action) {
      case 'play': {
        try {
          await video.play();
          outcome = { ok: true, data: { paused: false } };
        } catch (err) {
          outcome = { ok: false, error: `播放失败: ${err?.message || String(err)}` };
        }
        break;
      }
      case 'pause': {
        video.pause();
        outcome = { ok: true, data: { paused: true } };
        break;
      }
      case 'play_pause': {
        if (video.paused || video.ended) {
          try {
            await video.play();
            outcome = { ok: true, data: { paused: false } };
          } catch (err) {
            outcome = { ok: false, error: `播放失败: ${err?.message || String(err)}` };
          }
        } else {
          video.pause();
          outcome = { ok: true, data: { paused: true } };
        }
        break;
      }
      case 'seek': {
        const mode = String(payload.mode || 'relative').toLowerCase();
        const value = Number(payload.value ?? 0);
        if (!Number.isFinite(value)) {
          outcome = { ok: false, error: '无效的跳转时间参数' };
          break;
        }
        const rawTarget = mode === 'absolute' ? value : (video.currentTime || 0) + value;
        const maxDur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : Math.max(0, rawTarget);
        const clamped = clamp(rawTarget, 0, maxDur);
        video.currentTime = clamped;
        outcome = { ok: true, data: { position: Number(clamped.toFixed(2)) } };
        break;
      }
      case 'set_volume': {
        const mode = String(payload.mode || 'absolute').toLowerCase();
        const value = Number(payload.value ?? 0);
        if (!Number.isFinite(value)) {
          outcome = { ok: false, error: '无效的音量参数' };
          break;
        }
        const curVol = Math.round(clamp(video.volume ?? 1, 0, 1) * 100);
        const nextVol = clamp(mode === 'relative' ? curVol + value : value, 0, 100);
        video.volume = nextVol / 100;
        if (nextVol > 0 && video.muted) {
          video.muted = false;
        }
        outcome = { ok: true, data: { volume: Math.round(nextVol), muted: Boolean(video.muted) } };
        break;
      }
      case 'toggle_mute': {
        video.muted = !video.muted;
        outcome = { ok: true, data: { muted: Boolean(video.muted) } };
        break;
      }
      case 'toggle_fullscreen': {
        outcome = await toggleFullscreen(video, site);
        break;
      }
      case 'set_speed': {
        const value = Number(payload.value ?? 1.0);
        if (!Number.isFinite(value) || value <= 0) {
          outcome = { ok: false, error: '无效的倍速参数' };
          break;
        }
        const clampedRate = Number(clamp(value, 0.25, 4.0).toFixed(2));
        video.playbackRate = clampedRate;
        outcome = { ok: true, data: { speed: clampedRate } };
        break;
      }
      case 'next_episode': {
        outcome = handleEpisodeNav(site, 1);
        break;
      }
      case 'prev_episode': {
        outcome = handleEpisodeNav(site, -1);
        break;
      }
      case 'cycle_subtitle': {
        outcome = handleCycleSubtitle(video, site);
        break;
      }
      case 'set_subtitle': {
        outcome = handleSetSubtitle(video, site, payload);
        break;
      }
      case 'adjust_subtitle_delay': {
        outcome = handleAdjustSubtitleDelay(video, payload);
        break;
      }
      case 'cycle_audio': {
        outcome = handleCycleAudio(video, site);
        break;
      }
      case 'set_audio': {
        outcome = handleSetAudio(video, payload);
        break;
      }
      case 'screenshot': {
        outcome = captureVideoFrame(video);
        break;
      }
      default:
        outcome = { ok: false, error: `不支持的网页视频指令: ${action}` };
    }

    const freshState = buildStatePayload(video);
    return { ...outcome, state: freshState };
  }

  // -------------------------------------------------------------------------
  // Listeners & Observers
  // -------------------------------------------------------------------------

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (!message || typeof message !== 'object') {
      return false;
    }

    if (message.type === 'content_get_state') {
      const video = ensureVideoBinding();
      sendResponse({
        hasVideo: Boolean(video),
        state: buildStatePayload(video),
      });
      return false;
    }

    if (message.type === 'content_command') {
      executeCommand(String(message.action || ''), message.payload || {})
        .then((res) => sendResponse(res))
        .catch((err) =>
          sendResponse({
            ok: false,
            error: err?.message || String(err),
            state: buildStatePayload(currentVideo),
          }),
        );
      return true;
    }

    return false;
  });

  document.addEventListener('fullscreenchange', () => scheduleReport(true), { passive: true });
  document.addEventListener('webkitfullscreenchange', () => scheduleReport(true), { passive: true });
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden && currentVideo) {
      scheduleReport(true);
    }
  });

  const observer = new MutationObserver(() => {
    if (mutationTimer !== null) return;
    mutationTimer = setTimeout(() => {
      mutationTimer = null;
      const prev = currentVideo;
      const next = ensureVideoBinding();
      if (prev !== next) {
        pushStateToBackground(true);
      }
    }, 450);
  });

  if (document.documentElement) {
    observer.observe(document.documentElement, {
      childList: true,
      subtree: true,
    });
  }

  // Periodic 1s heartbeat while a video is bound & playing (and SPA URL/title change check).
  let lastUrl = window.location.href;
  setInterval(() => {
    const urlChanged = window.location.href !== lastUrl;
    if (urlChanged) {
      lastUrl = window.location.href;
    }
    const prev = currentVideo;
    const video = ensureVideoBinding();
    if (video !== prev || urlChanged) {
      pushStateToBackground(true);
      return;
    }
    if (video && !video.paused && !video.ended) {
      pushStateToBackground(false);
    }
  }, 1000);

  // Initial scan on load.
  if (ensureVideoBinding()) {
    pushStateToBackground(true);
  }
})();
