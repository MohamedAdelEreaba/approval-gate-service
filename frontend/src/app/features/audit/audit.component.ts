import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { AuditEvent, AuditVerify, Page } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';
import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-audit',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatProgressBarModule, AgoPipe, TranslatePipe,
  ],
  templateUrl: './audit.component.html',
  styleUrl: './audit.component.scss',
})
export class AuditComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);

  readonly page = signal<Page<AuditEvent> | null>(null);
  readonly loading = signal(true);
  readonly integrity = signal<AuditVerify | null>(null);
  readonly verifying = signal(false);
  action = '';
  target = '';

  ngOnInit(): void { this.load(); }

  /** Recompute the whole hash chain and surface the first break, if any. */
  verifyIntegrity(): void {
    this.verifying.set(true);
    this.admin.auditVerify().subscribe({
      next: (r) => { this.integrity.set(r); this.verifying.set(false); },
      error: (err) => { this.verifying.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  load(page = 1): void {
    this.loading.set(true);
    this.admin.listAudit(this.action.trim(), this.target.trim(), page).subscribe({
      next: (p) => { this.page.set(p); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  clear(): void { this.action = ''; this.target = ''; this.load(1); }

  /** run:7 → a link into the SPA; everything else stays plain text. */
  runIdOf(target: string): number | null {
    const m = /^run:(\d+)$/.exec(target || '');
    return m ? Number(m[1]) : null;
  }

  toneOf(action: string): string {
    if (action.includes('reject') || action.includes('deleted') || action.includes('revoked')) return 'rejected';
    if (action.includes('approved') || action.includes('created')) return 'approved';
    if (action.includes('expired') || action.includes('canceled')) return 'expired';
    return 'info';
  }

  pages(): number[] {
    const p = this.page();
    return p ? Array.from({ length: p.pages }, (_, i) => i + 1) : [];
  }
}
