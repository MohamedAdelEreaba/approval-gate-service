import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { ApiService } from '../../core/api.service';
import { ToastService } from '../../core/ui.service';

@Component({
  selector: 'ag-reset',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule, MatInputModule,
  ],
  template: `
  <div class="auth-wrap">
    <div class="auth-card">
      <div class="auth-mark">🛡️</div>
      <h1>Set a new password</h1>
      @if (!token) {
        <p class="ag-muted">This reset link is missing its token. Request a new one.</p>
        <a mat-flat-button color="primary" routerLink="/forgot">Request a reset link</a>
      } @else if (done()) {
        <p class="ag-muted">Your password has been reset. You can now sign in.</p>
        <a mat-flat-button color="primary" routerLink="/login">Go to sign in</a>
      } @else {
        <mat-form-field appearance="outline" class="full">
          <mat-label>New password</mat-label>
          <input matInput type="password" [(ngModel)]="nw" autocomplete="new-password" autofocus />
        </mat-form-field>
        <mat-form-field appearance="outline" class="full">
          <mat-label>Confirm new password</mat-label>
          <input matInput type="password" [(ngModel)]="confirm" (keyup.enter)="submit()"
                 autocomplete="new-password" />
        </mat-form-field>
        <button mat-flat-button color="primary" class="full"
                [disabled]="busy() || !nw" (click)="submit()">Reset password</button>
      }
    </div>
  </div>
  `,
  styles: [`
    .auth-wrap { min-height: 100vh; display: grid; place-items: center; padding: 24px; background: var(--ag-surface-2); }
    .auth-card { width: min(420px, 100%); background: var(--ag-surface); border: 1px solid var(--ag-border); border-radius: 16px; padding: 32px; text-align: center; box-shadow: var(--ag-shadow-lg); }
    .auth-mark { font-size: 40px; }
    h1 { font-size: 1.5rem; margin: 8px 0 14px; }
    .full { width: 100%; }
  `],
})
export class ResetComponent implements OnInit {
  private api = inject(ApiService);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private toast = inject(ToastService);

  readonly busy = signal(false);
  readonly done = signal(false);
  token = '';
  nw = ''; confirm = '';

  ngOnInit(): void {
    this.token = this.route.snapshot.queryParamMap.get('token') || '';
  }

  submit(): void {
    if (!this.nw) return;
    if (this.nw !== this.confirm) { this.toast.error('The passwords do not match.'); return; }
    this.busy.set(true);
    this.api.resetPassword(this.token, this.nw).subscribe({
      next: () => { this.busy.set(false); this.done.set(true); },
      error: (err) => { this.busy.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }
}
