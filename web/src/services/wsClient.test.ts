import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ConnectionStatus } from '../types/protocol';
import { LanZapperWsClient } from './wsClient';

class MockWebSocket {
  static CONNECTING = 0;
  static OPEN = 1;
  static CLOSING = 2;
  static CLOSED = 3;

  static instances: MockWebSocket[] = [];

  url: string;
  readyState = MockWebSocket.CONNECTING;
  sent: string[] = [];
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: CloseEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    MockWebSocket.instances.push(this);
  }

  send(data: string): void {
    this.sent.push(data);
  }

  close(code = 1000, reason = ''): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({ code, reason } as CloseEvent);
  }

  simulateOpen(): void {
    this.readyState = MockWebSocket.OPEN;
    this.onopen?.(new Event('open'));
  }

  simulateMessage(obj: unknown): void {
    this.onmessage?.({ data: JSON.stringify(obj) } as MessageEvent);
  }

  simulateClose(code = 1006, reason = 'abnormal'): void {
    this.readyState = MockWebSocket.CLOSED;
    this.onclose?.({ code, reason } as CloseEvent);
  }
}

describe('LanZapperWsClient', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    MockWebSocket.instances = [];
    // Ensure global WebSocket constants match
    vi.stubGlobal('WebSocket', MockWebSocket as unknown as typeof WebSocket);
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('connects with token, syncs state, handles heartbeat pong, and resolves commands', async () => {
    const statuses: ConnectionStatus[] = [];
    const onStateSync = vi.fn();
    const onLatency = vi.fn();

    const client = new LanZapperWsClient({
      WebSocketImpl: MockWebSocket as unknown as typeof WebSocket,
      urlBuilder: (tok) => `ws://127.0.0.1:8765/ws?token=${tok}`,
      onStatusChange: (s) => statuses.push(s),
      onStateSync,
      onLatency,
    });

    client.connect('abc123');
    expect(MockWebSocket.instances).toHaveLength(1);
    const sock = MockWebSocket.instances[0];
    expect(sock.url).toBe('ws://127.0.0.1:8765/ws?token=abc123');

    sock.simulateOpen();
    expect(statuses).toEqual(['connecting', 'connected']);

    // Initial ping sent on open
    expect(sock.sent.length).toBeGreaterThanOrEqual(1);
    const firstPing = JSON.parse(sock.sent[0]);
    expect(firstPing.type).toBe('ping');

    // Simulate pong -> records latency
    vi.advanceTimersByTime(25);
    sock.simulateMessage({ type: 'pong', ts: firstPing.ts });
    expect(onLatency).toHaveBeenCalledWith(25);

    // Simulate state_sync
    sock.simulateMessage({
      type: 'state_sync',
      payload: { adapter: 'mpv', title: 'Frieren EP01.mkv', paused: false },
    });
    expect(onStateSync).toHaveBeenCalledWith(
      expect.objectContaining({ adapter: 'mpv', title: 'Frieren EP01.mkv', paused: false }),
    );

    // Send command & resolve matching command_result
    const promise = client.sendCommand('seek', { mode: 'relative', value: 85 });
    const cmdMsg = JSON.parse(sock.sent[sock.sent.length - 1]);
    expect(cmdMsg.type).toBe('command');
    expect(cmdMsg.action).toBe('seek');
    expect(cmdMsg.payload).toEqual({ mode: 'relative', value: 85 });

    sock.simulateMessage({
      type: 'command_result',
      requestId: cmdMsg.requestId,
      ok: true,
      action: 'seek',
      data: { value: 85 },
      error: null,
    });

    const result = await promise;
    expect(result.ok).toBe(true);
    expect(result.data).toEqual({ value: 85 });

    client.dispose();
  });

  it('reconnects with exponential backoff and skips backoff immediately on visibilitychange & online', () => {
    const client = new LanZapperWsClient({
      WebSocketImpl: MockWebSocket as unknown as typeof WebSocket,
      urlBuilder: () => 'ws://127.0.0.1:8765/ws',
      initialBackoffMs: 500,
      maxBackoffMs: 4000,
    });

    client.connect('tok');
    const first = MockWebSocket.instances[0];
    first.simulateOpen();

    // Unexpected close triggers backoff (500ms)
    first.simulateClose(1006);
    expect(client.getStatus()).toBe('reconnecting');
    expect(MockWebSocket.instances).toHaveLength(1);

    vi.advanceTimersByTime(499);
    expect(MockWebSocket.instances).toHaveLength(1);
    vi.advanceTimersByTime(1);
    expect(MockWebSocket.instances).toHaveLength(2);

    // Close again -> next backoff is 1000ms
    const second = MockWebSocket.instances[1];
    second.simulateClose(1006);
    expect(MockWebSocket.instances).toHaveLength(2);

    // Phone unlocks: visibilitychange -> visible -> instant zero-delay reconnect!
    Object.defineProperty(document, 'visibilityState', {
      configurable: true,
      value: 'visible',
    });
    document.dispatchEvent(new Event('visibilitychange'));
    expect(MockWebSocket.instances).toHaveLength(3);

    // Close again -> network comes back online -> instant zero-delay reconnect!
    MockWebSocket.instances[2].simulateClose(1006);
    window.dispatchEvent(new Event('online'));
    expect(MockWebSocket.instances).toHaveLength(4);

    client.dispose();
  });

  it('stops reconnecting and fires onUnauthorized on WS close code 4401', () => {
    const onUnauthorized = vi.fn();
    const client = new LanZapperWsClient({
      WebSocketImpl: MockWebSocket as unknown as typeof WebSocket,
      urlBuilder: () => 'ws://127.0.0.1:8765/ws?token=bad',
      onUnauthorized,
    });

    client.connect('bad');
    MockWebSocket.instances[0].simulateClose(4401, 'Unauthorized');

    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    expect(client.getStatus()).toBe('unauthorized');

    vi.advanceTimersByTime(10000);
    expect(MockWebSocket.instances).toHaveLength(1);

    client.dispose();
  });
});
