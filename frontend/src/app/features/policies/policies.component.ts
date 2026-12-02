import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { AuthService } from '../../core/auth.service';
import { Page, Policy } from '../../core/models';
import {
  BoardView, PaginatorComponent, ViewToggleComponent,
} from '../../shared/board-controls.component';
import { ToastService } from '../../core/ui.service';

import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-policies',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatSelectModule, MatSlideToggleModule, MatProgressBarModule,
    MatTooltipModule, ViewToggleComponent, PaginatorComponent,
    TranslatePipe,
  ],
  templateUrl: './policies.component.html',
  styleUrl: './policies.component.scss',
})
export class PoliciesComponent implements OnInit {
  private admin = inject(AdminApiService);
  private router = inject(Router);
  private toast = inject(ToastService);
  auth = inject(AuthService);

  readonly page = signal<Page<Policy> | null>(null);
  readonly policies = signal<Policy[]>([]);
  readonly environments = signal<string[]>([]);
  readonly view = signal<BoardView>('list');
  query = '';
  pageSize = 25;
  readonly loading = signal(true);
  readonly creating = signal(false);
  readonly busy = signal(false);

  newPolicy = { key: '', name: '', pipelinePattern: '*', environmentPattern: '*', branchPattern: '*', priority: 0 };

  // dry-run panel
  readonly dryOpen = signal(false);
  dry = { pipeline: '', environment: '', branch: '' };
  readonly dryResult = signal<{ matched: Policy | null; fallback: string | null } | null>(null);

  ngOnInit(): void { this.load(); }

  load(page = 1): void {
    this.loading.set(true);
    this.admin.listPolicies(this.query, page, this.pageSize).subscribe({
      next: (r) => {
        this.page.set(r);
        this.policies.set(r.items);
        this.environments.set(r.environments);
        this.loading.set(false);
      },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  search(): void { this.load(1); }
  resize(size: number): void { this.pageSize = size; this.load(1); }

  /** Four-eyes: some responses are a pending change request, not the applied change. */
  private handledAsPending(res: unknown): boolean {
    if (res && (res as { pending?: boolean }).pending) {
      this.toast.ok('Submitted for approval — a second administrator must approve it.');
      this.router.navigate(['/policy-changes']);
      return true;
    }
    return false;
  }

  create(): void {
    if (!this.newPolicy.name.trim() || this.busy()) return;
    this.busy.set(true);
    this.admin.createPolicy(this.newPolicy).subscribe({
      next: (p) => {
        this.busy.set(false);
        this.creating.set(false);
        if (this.handledAsPending(p)) return;
        this.toast.ok(`Policy “${p.key}” created — now add its stages.`);
        this.router.navigate(['/policies', p.id]);
      },
      error: (err) => { this.busy.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  toggleEnabled(p: Policy, enabled: boolean): void {
    this.admin.updatePolicy(p.id, { ...p, enabled }).subscribe({
      next: (updated) => {
        if (this.handledAsPending(updated)) return;
        this.policies.update((list) => list.map((x) => (x.id === p.id ? updated : x)));
        this.toast.ok(`“${p.key}” ${enabled ? 'enabled' : 'disabled'}.`);
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  remove(p: Policy): void {
    if (!confirm(`Delete policy “${p.key}”? Runs it already created are unaffected.`)) return;
    this.admin.deletePolicy(p.id).subscribe({
      next: (res) => { if (this.handledAsPending(res)) return;
        this.toast.ok(`Policy “${p.key}” deleted.`); this.load(); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  // ---- policy-as-code: export / import --------------------------------------
  exportPolicies(): void {
    this.admin.exportPolicies().subscribe({
      next: (data) => {
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url; a.download = 'policies.json'; a.click();
        URL.revokeObjectURL(url);
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  importPolicies(input: HTMLInputElement): void {
    const file = input.files?.[0];
    input.value = '';
    if (!file) return;
    file.text().then((text) => {
      let parsed: { policies?: unknown[] };
      try { parsed = JSON.parse(text); }
      catch { this.toast.error('That file is not valid JSON.'); return; }
      const policies = parsed.policies || (Array.isArray(parsed) ? parsed : []);
      const replace = confirm('Update policies whose key already exists? '
        + 'OK = overwrite existing, Cancel = only add new ones.');
      this.admin.importPolicies(policies as unknown[], replace).subscribe({
        next: (r) => { this.toast.ok(`Imported: ${r.created} added, ${r.updated} updated, `
          + `${r.skipped} skipped.`); this.load(); },
        error: (err) => this.toast.error(this.toast.fromError(err)),
      });
    });
  }

  runDryRun(): void {
    this.admin.dryRun(this.dry.pipeline, this.dry.environment, this.dry.branch).subscribe({
      next: (r) => this.dryResult.set({ matched: r.matched, fallback: r.fallback }),
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  summary(p: Policy): string {
    if (!p.stages.length) return 'no stages';
    return p.stages.map((s) => `${s.name} (${s.minApprovals}×${s.approverRole})`).join('  →  ');
  }
}
