import { Injectable, computed, effect, signal } from '@angular/core';

export interface LocaleInfo { code: string; name: string; dir: 'ltr' | 'rtl'; isDefault?: boolean; }

const LANG_KEY = 'ag-lang';
const CACHE_KEY = 'ag-i18n-cache';   // { code, dir, messages } of the last-loaded locale
const LOCALES_KEY = 'ag-i18n-locales';

/**
 * Database-driven localisation. The catalogue lives in the backend
 * (`/api/i18n/*`) and is edited from the admin **Translations** page, so strings
 * and whole languages change at runtime with no rebuild. This service loads the
 * active locale's map, exposes `t(key)` (used via the `| t` pipe), and mirrors the
 * document to RTL when the locale says so.
 *
 * A localStorage cache paints instantly on reload; the network refresh then
 * reconciles. `init()` runs as an APP_INITIALIZER so the first render is localised.
 */
@Injectable({ providedIn: 'root' })
export class I18nService {
  readonly lang = signal<string>(this.cachedLang());
  readonly locales = signal<LocaleInfo[]>(this.cachedLocales());
  private readonly messages = signal<Record<string, string>>(this.cachedMessages());
  readonly dir = signal<'ltr' | 'rtl'>(this.cachedDir());
  readonly ready = signal(false);

  /** The locale to offer switching to next (simple two-language toggle, or cycle). */
  readonly nextLocale = computed<LocaleInfo | null>(() => {
    const list = this.locales();
    if (list.length < 2) return null;
    const i = list.findIndex((l) => l.code === this.lang());
    return list[(i + 1) % list.length];
  });

  constructor() {
    effect(() => {
      const root = document.documentElement;
      root.setAttribute('lang', this.lang());
      root.setAttribute('dir', this.dir());
    });
  }

  /** Load the locale list and the active locale's strings. Called before bootstrap. */
  async init(): Promise<void> {
    try {
      const locales = await this.fetchJson<{ items: LocaleInfo[]; default: string }>(
        '/api/i18n/locales');
      if (locales?.items?.length) {
        this.locales.set(locales.items);
        try { localStorage.setItem(LOCALES_KEY, JSON.stringify(locales.items)); } catch { /* */ }
      }
      const wanted = this.preferredCode(locales?.default || 'en');
      await this.load(wanted);
    } catch {
      // Offline / API down: fall back to whatever the cache holds.
    } finally {
      this.ready.set(true);
    }
  }

  /** Switch to a locale: fetch its map, apply direction, persist the choice. */
  async load(code: string): Promise<void> {
    try {
      const data = await this.fetchJson<{ code: string; dir: 'ltr' | 'rtl'; messages: Record<string, string> }>(
        `/api/i18n/${encodeURIComponent(code)}`);
      if (!data) return;
      this.lang.set(data.code);
      this.dir.set(data.dir === 'rtl' ? 'rtl' : 'ltr');
      this.messages.set(data.messages || {});
      try {
        localStorage.setItem(LANG_KEY, data.code);
        localStorage.setItem(CACHE_KEY, JSON.stringify(
          { code: data.code, dir: data.dir, messages: data.messages }));
      } catch { /* ignore */ }
    } catch { /* keep the current language on a failed switch */ }
  }

  /** Cycle to the next available language. */
  toggle(): void {
    const next = this.nextLocale();
    if (next) this.load(next.code);
  }

  /** Translate a key with optional `{name}` interpolation. Missing → the key. */
  t(key: string, params?: Record<string, string | number>): string {
    let s = this.messages()[key] ?? key;
    if (params) {
      for (const [k, v] of Object.entries(params)) s = s.replace(`{${k}}`, String(v));
    }
    return s;
  }

  // ---- helpers --------------------------------------------------------------
  private preferredCode(fallback: string): string {
    try {
      const saved = localStorage.getItem(LANG_KEY);
      if (saved) return saved;
    } catch { /* ignore */ }
    const nav = (navigator.language || '').slice(0, 2).toLowerCase();
    if (this.locales().some((l) => l.code === nav)) return nav;
    return fallback;
  }

  private async fetchJson<T>(url: string): Promise<T | null> {
    const res = await fetch(url, { headers: { Accept: 'application/json' } });
    return res.ok ? (res.json() as Promise<T>) : null;
  }

  private cachedMessages(): Record<string, string> {
    try {
      const c = JSON.parse(localStorage.getItem(CACHE_KEY) || 'null');
      return c?.messages ?? {};
    } catch { return {}; }
  }

  private cachedDir(): 'ltr' | 'rtl' {
    try {
      const c = JSON.parse(localStorage.getItem(CACHE_KEY) || 'null');
      return c?.dir === 'rtl' ? 'rtl' : 'ltr';
    } catch { return 'ltr'; }
  }

  private cachedLocales(): LocaleInfo[] {
    try { return JSON.parse(localStorage.getItem(LOCALES_KEY) || '[]'); }
    catch { return []; }
  }

  private cachedLang(): string {
    try { return localStorage.getItem(LANG_KEY) || 'en'; } catch { return 'en'; }
  }
}
