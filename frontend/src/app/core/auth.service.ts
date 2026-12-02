import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Observable, tap } from 'rxjs';
import { AuthConfig, Me, P } from './models';

/**
 * Owns the authenticated identity. The session itself is a same-origin cookie set
 * by the backend, so there is no token to store — we only cache who the cookie
 * belongs to. `me` is a signal the shell and guards read reactively.
 */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private http = inject(HttpClient);

  readonly me = signal<Me | null>(null);
  readonly config = signal<AuthConfig | null>(null);
  readonly ready = signal(false);

  readonly isAuthenticated = computed(() => this.me() !== null);

  /** The set of permissions in effect, recomputed whenever the identity changes. */
  private readonly held = computed(() => new Set(this.me()?.permissions ?? []));

  /**
   * Does the signed-in user hold ANY of these permissions?
   *
   * This is the only question the UI asks about authority — there is no
   * `isAdmin`. Nav entries, routes and every action button read from here, so a
   * role edited on the server changes the interface on the next sign-in with no
   * frontend release. The server re-checks all of it regardless; hiding a button
   * is a courtesy, not the control.
   */
  can(...permissions: string[]): boolean {
    const mine = this.held();
    return permissions.some((p) => mine.has(p));
  }

  /** Anyone whose view is not scoped to the runs they are involved in. */
  readonly seesAll = computed(() => this.held().has(P.RUN_VIEW_ALL));

  loadConfig(): Observable<AuthConfig> {
    return this.http.get<AuthConfig>('/api/auth/config').pipe(tap((c) => this.config.set(c)));
  }

  /** Called once at boot to resolve an existing session, if any. */
  bootstrap(): Promise<void> {
    return new Promise((resolve) => {
      this.http.get<Me>('/api/me').subscribe({
        next: (me) => { this.me.set(me); this.ready.set(true); resolve(); },
        error: () => { this.me.set(null); this.ready.set(true); resolve(); },
      });
    });
  }

  login(username: string, password: string): Observable<Me> {
    return this.http.post<Me>('/api/login', { username, password })
      .pipe(tap((me) => this.me.set(me)));
  }

  refresh(): Observable<Me> {
    return this.http.get<Me>('/api/me').pipe(tap((me) => this.me.set(me)));
  }

  logout(): Observable<unknown> {
    return this.http.post('/api/logout', {}).pipe(tap(() => this.me.set(null)));
  }
}
