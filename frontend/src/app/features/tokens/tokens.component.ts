import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { AdminApiService } from '../../core/admin-api.service';
import { ApiToken } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';
import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-tokens',
  imports: [
    CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatInputModule,
    MatProgressBarModule, MatSelectModule, AgoPipe, TranslatePipe,
  ],
  templateUrl: './tokens.component.html',
  styleUrl: './tokens.component.scss',
})
export class TokensComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);

  readonly tokens = signal<ApiToken[]>([]);
  readonly loading = signal(true);
  readonly creating = signal(false);
  /** The plaintext secret, shown exactly once right after minting. */
  readonly freshSecret = signal<string | null>(null);
  name = '';
  expiresInDays: number | null = 90;

  ngOnInit(): void { this.load(); }

  private load(): void {
    this.loading.set(true);
    this.admin.tokens().subscribe({
      next: (r) => { this.tokens.set(r.items); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  create(): void {
    const name = this.name.trim();
    if (!name || this.creating()) return;
    this.creating.set(true);
    this.admin.createToken(name, this.expiresInDays).subscribe({
      next: (r) => {
        this.creating.set(false);
        this.freshSecret.set(r.token);
        this.name = '';
        this.load();
      },
      error: (err) => { this.creating.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  copy(secret: string): void {
    navigator.clipboard?.writeText(secret).then(
      () => this.toast.ok('Token copied to clipboard.'),
      () => this.toast.error('Copy failed — select and copy it manually.'),
    );
  }

  dismissSecret(): void { this.freshSecret.set(null); }

  revoke(t: ApiToken): void {
    if (!confirm(`Revoke “${t.name}”? Anything using it stops working immediately.`)) return;
    this.admin.revokeToken(t.id).subscribe({
      next: () => { this.toast.ok('Token revoked.'); this.load(); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }
}
