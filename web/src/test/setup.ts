import '@testing-library/jest-dom';
import { vi } from 'vitest';

Object.defineProperty(navigator, 'vibrate', {
  configurable: true,
  writable: true,
  value: vi.fn(),
});
