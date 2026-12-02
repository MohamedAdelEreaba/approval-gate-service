import { Injectable, effect, inject, signal } from '@angular/core';
import { MatSnackBar } from '@angular/material/snack-bar';

/** Toasts + confirm helpers, so components don't each wire up MatSnackBar. */
@Injectable({ providedIn: 'root' })
export class ToastService {
  private snack = inject(MatSnackBar);

  ok(message: string): void {
    this.snack.open(message, 'Dismiss',
      { duration: 3500, panelClass: 'ag-snack-ok', horizontalPosition: 'right' });
  }

  error(message: string): void {
    this.snack.open(message, 'Dismiss',
      { duration: 6000, panelClass: 'ag-snack-error', horizontalPosition: 'right' });
  }

  /** Pull a human message out of an HttpErrorResponse-ish object. */
  fromError(err: unknown, fallback = 'Something went wrong.'): string {
    const e = err as { error?: { detail?: unknown }; message?: string };
    const detail = e?.error?.detail;
    if (typeof detail === 'string') return detail;
    // FastAPI validation errors arrive as a list of {loc, msg, type}.
    if (Array.isArray(detail) && detail.length > 0) {
      const first = detail[0] as { msg?: string };
      if (first?.msg) return first.msg;
    }
    return e?.message || fallback;
  }
}

const THEME_KEY = 'ag-theme';
type Mode = 'light' | 'dark';

/** Light/dark theme, persisted, defaulting to the OS preference. */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  readonly mode = signal<Mode>(this.initial());

  constructor() {
    effect(() => {
      const m = this.mode();
      // Material emits `light-dark()` values, so the active `color-scheme` picks
      // the palette. The class pins it rather than leaving it to the OS.
      const root = document.documentElement;
      root.classList.toggle('dark', m === 'dark');
      root.classList.toggle('light', m === 'light');
      try { localStorage.setItem(THEME_KEY, m); } catch { /* ignore */ }
    });
  }

  toggle(): void {
    this.mode.set(this.mode() === 'dark' ? 'light' : 'dark');
  }

  private initial(): Mode {
    try {
      const saved = localStorage.getItem(THEME_KEY) as Mode | null;
      if (saved === 'light' || saved === 'dark') return saved;
    } catch { /* ignore */ }
    return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
}
