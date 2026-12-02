import { Injectable, inject, signal } from '@angular/core';
import { Subscription, timer } from 'rxjs';
import { switchMap } from 'rxjs/operators';
import { ApiService } from './api.service';
import { NotificationFeed } from './models';

const POLL_MS = 15000;

/**
 * Polls the backend for builds that arrived since the last look and surfaces them
 * to the toolbar bell. The first poll establishes the marker (reports nothing),
 * so opening the app never floods the bell with builds already on screen.
 */
@Injectable({ providedIn: 'root' })
export class NotifyService {
  private api = inject(ApiService);
  private sub?: Subscription;
  private since = -1;

  readonly items = signal<NotificationFeed['items']>([]);
  readonly unseen = signal(0);
  readonly forYou = signal(0);

  start(): void {
    if (this.sub) return;
    this.sub = timer(0, POLL_MS)
      .pipe(switchMap(() => this.api.notifications(this.since)))
      .subscribe({
        next: (feed) => this.absorb(feed),
        error: () => { /* transient; next tick retries */ },
      });
  }

  stop(): void {
    this.sub?.unsubscribe();
    this.sub = undefined;
    this.since = -1;
    this.items.set([]);
    this.unseen.set(0);
    this.forYou.set(0);
  }

  /** User opened the bell — clear the badge but keep the list. */
  markSeen(): void {
    this.unseen.set(0);
  }

  clear(): void {
    this.items.set([]);
    this.unseen.set(0);
    this.forYou.set(0);
  }

  private absorb(feed: NotificationFeed): void {
    const first = this.since < 0;
    this.since = feed.latest;
    if (first || feed.new === 0) return;
    const merged = [...feed.items, ...this.items()].slice(0, 40);
    this.items.set(merged);
    this.unseen.update((n) => n + feed.new);
    this.forYou.update((n) => n + feed.forYou);
  }
}
