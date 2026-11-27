export function hapticTap(duration = 15): void {
  try {
    if (typeof navigator !== 'undefined' && typeof navigator.vibrate === 'function') {
      navigator.vibrate(duration);
    }
  } catch {
    // Silently ignore if vibration is restricted by browser policy
  }
}

export function hapticDouble(): void {
  try {
    if (typeof navigator !== 'undefined' && typeof navigator.vibrate === 'function') {
      navigator.vibrate([12, 36, 16]);
    }
  } catch {
    // Ignore
  }
}

export function hapticHeavy(): void {
  hapticTap(24);
}
