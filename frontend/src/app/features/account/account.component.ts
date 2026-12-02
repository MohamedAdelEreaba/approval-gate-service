import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { NotifyPrefs } from '../../core/models';
import { ToastService } from '../../core/ui.service';

@Component({
  selector: 'ag-account',
  imports: [
    CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatInputModule,
    MatSlideToggleModule,
  ],
  template: `
  <div class="ag-page narrow">
    <div class="ag-page-head"><div>
      <h1>My account</h1>
      <p>{{ auth.me()?.displayName }} · <span class="ag-mono">{{ auth.me()?.username }}</span></p>
    </div></div>

    <!-- notification preferences -->
    <div class="ag-card block">
      <h2>Notifications</h2>
      <p class="ag-muted sub">Choose which events reach you by email.</p>
      @if (prefs(); as p) {
        <div class="master">
          <div>
            <b>Email me</b>
            <span class="ag-muted">Master switch — off silences every email below</span>
          </div>
          <mat-slide-toggle [ngModel]="p.email" (ngModelChange)="setEmail($event)"></mat-slide-toggle>
        </div>
        <ul class="events" [class.dim]="!p.email">
          @for (e of events(); track e.key) {
            <li>
              <span>{{ e.label }}</span>
              <mat-slide-toggle [disabled]="!p.email" [ngModel]="p.events[e.key]"
                                (ngModelChange)="setEvent(e.key, $event)"></mat-slide-toggle>
            </li>
          }
        </ul>
      }
    </div>

    <!-- change password (local accounts only) -->
    @if (auth.me()?.authSource === 'local') {
      <div class="ag-card block">
        <h2>Change password</h2>
        <p class="ag-muted sub">Update the password for your local sign-in.</p>
        <div class="pw-form">
          <mat-form-field appearance="outline">
            <mat-label>Current password</mat-label>
            <input matInput type="password" [(ngModel)]="cur" autocomplete="current-password" />
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>New password</mat-label>
            <input matInput type="password" [(ngModel)]="nw" autocomplete="new-password" />
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Confirm new password</mat-label>
            <input matInput type="password" [(ngModel)]="confirm" autocomplete="new-password" />
          </mat-form-field>
          <div class="pw-actions">
            <button mat-flat-button color="primary" [disabled]="busy() || !cur || !nw"
                    (click)="changePassword()">Update password</button>
          </div>
        </div>
      </div>
    } @else {
      <div class="ag-card block">
        <h2>Password</h2>
        <p class="ag-muted">This account signs in through Keycloak — manage its password there.</p>
      </div>
    }
  </div>
  `,
  styles: [`
    .narrow { max-width: 720px; }
    .block { margin-bottom: 22px; padding: 24px 26px; }
    .block h2 { font-size: 1.1rem; margin: 0; }
    .sub { margin: 6px 0 20px; font-size: .86rem; }
    .master {
      display: flex; align-items: center; justify-content: space-between; gap: 16px;
      padding: 16px 18px; border: 1px solid var(--ag-border); border-radius: 12px;
      background: var(--ag-surface-2); margin-bottom: 6px;
    }
    .master b { display: block; font-size: .92rem; margin-bottom: 2px; }
    .master span { font-size: .82rem; }
    .events { list-style: none; margin: 6px 0 0; padding: 0 2px; }
    .events.dim { opacity: .45; }
    .events li { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 16px 0; border-top: 1px solid var(--ag-border); font-size: .92rem; }
    .events li:first-child { border-top: 0; }
    .pw-form { display: flex; flex-direction: column; gap: 6px; max-width: 420px; }
    .pw-form mat-form-field { width: 100%; }
    .pw-actions { margin-top: 10px; }
  `],
})
export class AccountComponent implements OnInit {
  private api = inject(ApiService);
  private toast = inject(ToastService);
  auth = inject(AuthService);

  readonly prefs = signal<NotifyPrefs | null>(null);
  readonly events = signal<{ key: string; label: string }[]>([]);
  readonly busy = signal(false);
  cur = ''; nw = ''; confirm = '';

  ngOnInit(): void {
    this.api.notifyPrefs().subscribe({
      next: (r) => { this.prefs.set(r.prefs); this.events.set(r.events); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  private savePrefs(): void {
    const p = this.prefs();
    if (!p) return;
    this.api.setNotifyPrefs(p).subscribe({
      next: (r) => this.prefs.set(r.prefs),
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  setEmail(on: boolean): void {
    const p = this.prefs(); if (!p) return;
    this.prefs.set({ ...p, email: on }); this.savePrefs();
  }
  setEvent(key: string, on: boolean): void {
    const p = this.prefs(); if (!p) return;
    this.prefs.set({ ...p, events: { ...p.events, [key]: on } }); this.savePrefs();
  }

  changePassword(): void {
    if (this.nw !== this.confirm) { this.toast.error('The new passwords do not match.'); return; }
    this.busy.set(true);
    this.api.changePassword(this.cur, this.nw).subscribe({
      next: () => { this.busy.set(false); this.cur = this.nw = this.confirm = '';
        this.toast.ok('Password updated.'); },
      error: (err) => { this.busy.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }
}
