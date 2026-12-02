import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormBuilder, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { AuthService } from '../../core/auth.service';
import { ThemeService, ToastService } from '../../core/ui.service';
import { I18nService } from '../../core/i18n.service';
import { TranslatePipe } from '../../core/i18n.pipe';

interface Demo { user: string; label: string; note: string; }

@Component({
  selector: 'ag-login',
  imports: [
    CommonModule, RouterModule, ReactiveFormsModule, MatFormFieldModule, MatInputModule,
    MatButtonModule, MatProgressBarModule, TranslatePipe,
  ],
  templateUrl: './login.component.html',
  styleUrl: './login.component.scss',
})
export class LoginComponent implements OnInit {
  private fb = inject(FormBuilder);
  private router = inject(Router);
  private route = inject(ActivatedRoute);
  auth = inject(AuthService);
  theme = inject(ThemeService);
  i18n = inject(I18nService);
  private toast = inject(ToastService);

  readonly busy = signal(false);
  readonly error = signal('');
  readonly notice = signal('');
  private returnUrl = '/';

  form = this.fb.nonNullable.group({
    username: ['', Validators.required],
    password: ['', Validators.required],
  });

  readonly demos: Demo[] = [
    { user: 'admin', label: 'admin', note: 'Superadmin · users & groups' },
    { user: 'policyadmin', label: 'policyadmin', note: 'Admin · policies & approvals' },
    { user: 'auditor', label: 'auditor', note: 'Auditor · read-only' },
    { user: 'lead', label: 'lead', note: 'Approver · team lead' },
  ];

  ngOnInit(): void {
    const params = this.route.snapshot.queryParamMap;
    this.returnUrl = params.get('returnUrl') || '/';
    // Why we are here, when it was not a deliberate sign-out.
    if (params.get('reason') === 'expired') {
      this.notice.set('You were signed out after a period of inactivity. Please sign in again.');
    }
    // Errors handed back by the Keycloak redirect flow.
    const failed = params.get('error');
    if (failed) this.error.set(failed);
    if (this.auth.isAuthenticated()) {
      this.router.navigateByUrl(this.returnUrl);
      return;
    }
    if (!this.auth.config()) this.auth.loadConfig().subscribe({ error: () => undefined });
  }

  fill(user: string): void {
    this.form.patchValue({ username: user, password: user });
  }

  submit(): void {
    if (this.form.invalid || this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    const { username, password } = this.form.getRawValue();
    this.auth.login(username, password).subscribe({
      next: () => {
        this.busy.set(false);
        this.router.navigateByUrl(this.returnUrl);
      },
      error: (err) => {
        this.busy.set(false);
        this.error.set(this.toast.fromError(err, 'Invalid username or password.'));
      },
    });
  }

  keycloak(): void {
    const url = this.auth.config()?.keycloakLoginUrl;
    if (url) window.location.href = url;
  }
}
