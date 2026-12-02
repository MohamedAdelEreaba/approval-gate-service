import { CommonModule } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { RouterModule } from '@angular/router';
import { ApiService } from '../../core/api.service';

@Component({
  selector: 'ag-forgot',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule, MatInputModule,
  ],
  template: `
  <div class="auth-wrap">
    <div class="auth-card">
      <div class="auth-mark">🛡️</div>
      <h1>Reset your password</h1>
      @if (sent()) {
        <p class="ag-muted">If that account exists, we've emailed a reset link. It's valid
          for 30 minutes. Check your inbox.</p>
        <a mat-flat-button color="primary" routerLink="/login">Back to sign in</a>
      } @else {
        <p class="ag-muted">Enter your username or email and we'll send a reset link.</p>
        <mat-form-field appearance="outline" class="full">
          <mat-label>Username or email</mat-label>
          <input matInput [(ngModel)]="identifier" (keyup.enter)="submit()" autofocus />
        </mat-form-field>
        <button mat-flat-button color="primary" class="full" [disabled]="busy() || !identifier.trim()"
                (click)="submit()">Send reset link</button>
        <a class="back" routerLink="/login">Back to sign in</a>
      }
    </div>
  </div>
  `,
  styles: [`
    .auth-wrap { min-height: 100vh; display: grid; place-items: center; padding: 24px; background: var(--ag-surface-2); }
    .auth-card { width: min(420px, 100%); background: var(--ag-surface); border: 1px solid var(--ag-border); border-radius: 16px; padding: 32px; text-align: center; box-shadow: var(--ag-shadow-lg); }
    .auth-mark { font-size: 40px; }
    h1 { font-size: 1.5rem; margin: 8px 0 6px; }
    .full { width: 100%; }
    .back { display: inline-block; margin-top: 14px; color: var(--ag-text-dim); font-size: .85rem; }
  `],
})
export class ForgotComponent {
  private api = inject(ApiService);
  readonly busy = signal(false);
  readonly sent = signal(false);
  identifier = '';

  submit(): void {
    if (!this.identifier.trim()) return;
    this.busy.set(true);
    this.api.forgotPassword(this.identifier.trim()).subscribe({
      next: () => { this.busy.set(false); this.sent.set(true); },
      error: () => { this.busy.set(false); this.sent.set(true); },   // never reveal
    });
  }
}
