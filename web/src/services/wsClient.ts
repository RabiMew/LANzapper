import type {
  CommandAction,
  ConnectionStatus,
  PlayerState,
  WsCommandMessage,
  WsCommandResult,
  WsServerMessage,
} from '../types/protocol';

export interface WsClientCallbacks {
  onStatusChange?: (status: ConnectionStatus) => void;
  onStateSync?: (state: Partial<PlayerState>) => void;
  onCommandResult?: (result: WsCommandResult) => void;
  onLatency?: (latencyMs: number) => void;
  onUnauthorized?: () => void;
}

export interface WsClientOptions extends WsClientCallbacks {
  urlBuilder?: (token: string | null) => string;
  WebSocketImpl?: typeof WebSocket;
  heartbeatIntervalMs?: number;
  pongTimeoutMs?: number;
  initialBackoffMs?: number;
  maxBackoffMs?: number;
  commandTimeoutMs?: number;
}

interface PendingCommand {
  resolve: (result: WsCommandResult) => void;
  reject: (err: Error) => void;
  timer: ReturnType<typeof setTimeout>;
}

export function defaultBuildWsUrl(token: string | null): string {
  const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  const query = token ? `?token=${encodeURIComponent(token)}` : '';
  return `${protocol}//${window.location.host}/ws${query}`;
}

export class LanZapperWsClient {
  private ws: WebSocket | null = null;
  private token: string | null = null;
  private disposed = false;
  private shouldReconnect = false;
  private reconnectAttempts = 0;
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  private pongTimeoutTimer: ReturnType<typeof setTimeout> | null = null;
  private requestCounter = 0;
  private pendingCommands = new Map<string, PendingCommand>();
  private status: ConnectionStatus = 'disconnected';
  private listenersAttached = false;

  private readonly urlBuilder: (token: string | null) => string;
  private readonly WebSocketImpl: typeof WebSocket;
  private readonly heartbeatIntervalMs: number;
  private readonly pongTimeoutMs: number;
  private readonly initialBackoffMs: number;
  private readonly maxBackoffMs: number;
  private readonly commandTimeoutMs: number;
  private readonly callbacks: WsClientCallbacks;

  constructor(options: WsClientOptions = {}) {
    this.urlBuilder = options.urlBuilder ?? defaultBuildWsUrl;
    this.WebSocketImpl = options.WebSocketImpl ?? WebSocket;
    this.heartbeatIntervalMs = options.heartbeatIntervalMs ?? 15000;
    this.pongTimeoutMs = options.pongTimeoutMs ?? 8000;
    this.initialBackoffMs = options.initialBackoffMs ?? 300;
    this.maxBackoffMs = options.maxBackoffMs ?? 5000;
    this.commandTimeoutMs = options.commandTimeoutMs ?? 8000;
    this.callbacks = {
      onStatusChange: options.onStatusChange,
      onStateSync: options.onStateSync,
      onCommandResult: options.onCommandResult,
      onLatency: options.onLatency,
      onUnauthorized: options.onUnauthorized,
    };
  }

  getStatus(): ConnectionStatus {
    return this.status;
  }

  connect(token: string | null): void {
    this.disposed = false;
    this.token = token;
    this.shouldReconnect = true;
    this.reconnectAttempts = 0;
    this.attachLifecycleListeners();
    this.openSocket(false);
  }

  disconnect(): void {
    this.shouldReconnect = false;
    this.clearTimers();
    this.rejectAllPending('WebSocket disconnected');
    if (this.ws) {
      const sock = this.ws;
      this.ws = null;
      sock.onopen = null;
      sock.onmessage = null;
      sock.onclose = null;
      sock.onerror = null;
      try {
        sock.close(1000, 'client disconnect');
      } catch {
        // Ignore close errors
      }
    }
    this.setStatus('disconnected');
  }

  dispose(): void {
    this.disposed = true;
    this.detachLifecycleListeners();
    this.disconnect();
  }

  /**
   * Immediately reconnect without backoff delay (e.g. phone unlock / visibilitychange / online).
   * If socket claims to be OPEN, sends an immediate liveness ping + state sync request.
   */
  reconnectNow(): void {
    if (this.disposed || !this.shouldReconnect || this.status === 'unauthorized') {
      return;
    }

    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.sendPing(2500);
      this.sendFireAndForget('get_state');
      return;
    }

    if (this.ws && this.ws.readyState === WebSocket.CONNECTING) {
      return;
    }

    this.clearReconnectTimer();
    this.reconnectAttempts = 0;
    this.openSocket(true);
  }

  sendCommand(
    action: CommandAction,
    payload: Record<string, unknown> = {},
  ): Promise<WsCommandResult> {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return Promise.reject(new Error('未连接到电脑端，请稍候重试'));
    }

    const requestId = `req_${Date.now()}_${++this.requestCounter}`;
    const message: WsCommandMessage = {
      type: 'command',
      requestId,
      action,
      payload,
    };

    return new Promise<WsCommandResult>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pendingCommands.delete(requestId);
        reject(new Error('指令响应超时'));
      }, this.commandTimeoutMs);

      this.pendingCommands.set(requestId, { resolve, reject, timer });

      try {
        this.ws?.send(JSON.stringify(message));
      } catch (err) {
        clearTimeout(timer);
        this.pendingCommands.delete(requestId);
        reject(err instanceof Error ? err : new Error('发送指令失败'));
      }
    });
  }

  sendFireAndForget(action: CommandAction, payload: Record<string, unknown> = {}): boolean {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
      return false;
    }
    const requestId = `ff_${++this.requestCounter}`;
    const message: WsCommandMessage = {
      type: 'command',
      requestId,
      action,
      payload,
    };
    try {
      this.ws.send(JSON.stringify(message));
      return true;
    } catch {
      return false;
    }
  }

  private openSocket(isReconnect: boolean): void {
    if (this.disposed) return;

    this.clearTimers();
    if (this.ws) {
      const prev = this.ws;
      this.ws = null;
      prev.onopen = null;
      prev.onmessage = null;
      prev.onclose = null;
      prev.onerror = null;
      try {
        prev.close();
      } catch {
        // Ignore
      }
    }

    this.setStatus(isReconnect ? 'reconnecting' : 'connecting');

    let ws: WebSocket;
    try {
      ws = new this.WebSocketImpl(this.urlBuilder(this.token));
    } catch {
      this.scheduleReconnect();
      return;
    }

    this.ws = ws;

    ws.onopen = () => {
      if (this.ws !== ws || this.disposed) return;
      this.reconnectAttempts = 0;
      this.setStatus('connected');
      this.startHeartbeat();
      this.sendPing();
    };

    ws.onmessage = (event: MessageEvent) => {
      if (this.ws !== ws || this.disposed) return;
      this.handleMessage(event.data);
    };

    ws.onerror = () => {
      // onclose handles reconnect transitions consistently
    };

    ws.onclose = (event: CloseEvent) => {
      if (this.ws !== ws) return;
      this.ws = null;
      this.clearHeartbeat();
      this.rejectAllPending('连接已断开');

      if (event.code === 4401) {
        this.shouldReconnect = false;
        this.setStatus('unauthorized');
        this.callbacks.onUnauthorized?.();
        return;
      }

      if (this.shouldReconnect && !this.disposed) {
        this.setStatus('reconnecting');
        this.scheduleReconnect();
      } else {
        this.setStatus('disconnected');
      }
    };
  }

  private handleMessage(rawData: unknown): void {
    if (typeof rawData !== 'string') return;
    let parsed: WsServerMessage;
    try {
      parsed = JSON.parse(rawData) as WsServerMessage;
    } catch {
      return;
    }

    if (parsed.type === 'pong') {
      this.clearPongTimeout();
      if (typeof parsed.ts === 'number') {
        const rtt = Math.max(0, Date.now() - parsed.ts);
        this.callbacks.onLatency?.(rtt);
      }
      return;
    }

    if (parsed.type === 'state_sync' && parsed.payload) {
      this.callbacks.onStateSync?.(parsed.payload);
      return;
    }

    if (parsed.type === 'command_result') {
      const pending = this.pendingCommands.get(parsed.requestId);
      if (pending) {
        clearTimeout(pending.timer);
        this.pendingCommands.delete(parsed.requestId);
        pending.resolve(parsed);
      }
      this.callbacks.onCommandResult?.(parsed);
    }
  }

  private startHeartbeat(): void {
    this.clearHeartbeat();
    this.heartbeatTimer = setInterval(() => {
      this.sendPing();
    }, this.heartbeatIntervalMs);
  }

  private sendPing(timeoutOverrideMs?: number): void {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return;
    try {
      this.ws.send(JSON.stringify({ type: 'ping', ts: Date.now() }));
      this.clearPongTimeout();
      this.pongTimeoutTimer = setTimeout(() => {
        if (this.ws) {
          try {
            this.ws.close(4000, 'ping timeout');
          } catch {
            // Force immediate reconnect if close throws
            this.openSocket(true);
          }
        }
      }, timeoutOverrideMs ?? this.pongTimeoutMs);
    } catch {
      this.openSocket(true);
    }
  }

  private scheduleReconnect(): void {
    this.clearReconnectTimer();
    const delay = Math.min(
      this.initialBackoffMs * Math.pow(2, this.reconnectAttempts),
      this.maxBackoffMs,
    );
    this.reconnectAttempts += 1;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      if (this.shouldReconnect && !this.disposed) {
        this.openSocket(true);
      }
    }, delay);
  }

  private handleVisibilityChange = (): void => {
    if (typeof document !== 'undefined' && document.visibilityState === 'visible') {
      this.reconnectNow();
    }
  };

  private handleOnline = (): void => {
    this.reconnectNow();
  };

  private attachLifecycleListeners(): void {
    if (this.listenersAttached) return;
    this.listenersAttached = true;
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', this.handleVisibilityChange);
    }
    if (typeof window !== 'undefined') {
      window.addEventListener('online', this.handleOnline);
    }
  }

  private detachLifecycleListeners(): void {
    if (!this.listenersAttached) return;
    this.listenersAttached = false;
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', this.handleVisibilityChange);
    }
    if (typeof window !== 'undefined') {
      window.removeEventListener('online', this.handleOnline);
    }
  }

  private setStatus(next: ConnectionStatus): void {
    if (this.status !== next) {
      this.status = next;
      this.callbacks.onStatusChange?.(next);
    }
  }

  private clearReconnectTimer(): void {
    if (this.reconnectTimer !== null) {
      clearTimeout(this.reconnectTimer);
      this.reconnectTimer = null;
    }
  }

  private clearPongTimeout(): void {
    if (this.pongTimeoutTimer !== null) {
      clearTimeout(this.pongTimeoutTimer);
      this.pongTimeoutTimer = null;
    }
  }

  private clearHeartbeat(): void {
    if (this.heartbeatTimer !== null) {
      clearInterval(this.heartbeatTimer);
      this.heartbeatTimer = null;
    }
    this.clearPongTimeout();
  }

  private clearTimers(): void {
    this.clearReconnectTimer();
    this.clearHeartbeat();
  }

  private rejectAllPending(reason: string): void {
    for (const [, pending] of this.pendingCommands) {
      clearTimeout(pending.timer);
      pending.reject(new Error(reason));
    }
    this.pendingCommands.clear();
  }
}
