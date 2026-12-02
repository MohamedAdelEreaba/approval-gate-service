import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { AdminApiService } from '../../core/admin-api.service';
import { PolicyChange } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';

/** Fields worth showing in the before/after diff. */
const DIFF_FIELDS = [
  ['name', 'Name'], ['pipelinePattern', 'Pipeline'], ['environmentPattern', 'Environment'],
  ['branchPattern', 'Branch'], ['priority', 'Priority'], ['enabled', 'Enabled'],
  ['ttlHours', 'TTL (h)'], ['slaHours', 'SLA (h)'], ['escalateHours', 'Escalate (h)'],
  ['escalateRole', 'Escalate role'], ['autoApproveEnabled', 'Auto-approve'],
] as const;

@Component({
  selector: 'ag-policy-changes',
  imports: [CommonModule, MatButtonModule, MatProgressBarModule, AgoPipe],
  template: `
  <div class="ag-page">
    <div class="ag-page-head">
      <div>
        <h1>Policy changes</h1>
        <p>Four-eyes control: a policy edit is applied only after a <b>different</b>
          administrator approves it. Enable this under Settings → Governance.</p>
      </div>
    </div>

    @if (loading()) { <mat-progress-bar mode="indeterminate"></mat-progress-bar> }

    @if (!loading() && rows().length === 0) {
      <div class="ag-empty"><span class="material-symbols-outlined">fact_check</span>
        <p>No policy changes recorded.</p></div>
    }

    @for (c of rows(); track c.id) {
      <div class="ag-card cr" [class.pending]="c.status === 'pending'">
        <div class="cr-head">
          <span class="ag-chip" [class.pending]="c.status==='pending'"
                [class.approved]="c.status==='applied'" [class.rejected]="c.status==='rejected'">
            {{ c.status }}</span>
          <b>{{ c.action }} · {{ c.policyKey }}</b>
          <span class="ag-spacer"></span>
          <span class="ag-muted">by {{ c.author }} · {{ c.createdAt | ago }}</span>
        </div>

        @if (c.action !== 'delete') {
          <table class="diff">
            <thead><tr><th></th><th>Before</th><th>After</th></tr></thead>
            <tbody>
              @for (row of diff(c); track row.key) {
                <tr [class.changed]="row.changed">
                  <td class="k">{{ row.label }}</td>
                  <td class="ag-muted">{{ row.before }}</td>
                  <td [class.new]="row.changed">{{ row.after }}</td>
                </tr>
              }
            </tbody>
          </table>
        } @else {
          <p class="ag-muted">This request deletes the policy <b>{{ c.policyKey }}</b>.</p>
        }

        @if (c.status === 'pending') {
          <div class="cr-actions">
            <button mat-flat-button color="primary" (click)="approve(c)">
              <span class="material-symbols-outlined">check</span> Approve &amp; apply
            </button>
            <button mat-stroked-button class="danger" (click)="reject(c)">
              <span class="material-symbols-outlined">close</span> Reject
            </button>
          </div>
        } @else if (c.reviewer) {
          <p class="ag-muted reviewed">{{ c.status }} by {{ c.reviewer }} · {{ c.reviewedAt | ago }}
            @if (c.reviewNote) { — “{{ c.reviewNote }}” }</p>
        }
      </div>
    }
  </div>
  `,
  styles: [`
    .cr { padding: 16px 18px; margin-bottom: 12px; }
    .cr.pending { border-color: color-mix(in srgb, var(--ag-primary) 40%, var(--ag-border)); }
    .cr-head { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; }
    .diff { width: 100%; border-collapse: collapse; font-size: .85rem; }
    .diff th { text-align: left; color: var(--ag-text-dim); font-weight: 600; padding: 4px 8px; }
    .diff td { padding: 4px 8px; border-top: 1px solid var(--ag-border); }
    .diff td.k { color: var(--ag-text-dim); width: 30%; }
    .diff tr.changed td.new { color: var(--ag-primary); font-weight: 600; }
    .cr-actions { display: flex; gap: 8px; margin-top: 12px; }
    .danger { color: var(--ag-danger); }
    .reviewed { margin-top: 10px; font-size: .84rem; }
  `],
})
export class PolicyChangesComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);

  readonly rows = signal<PolicyChange[]>([]);
  readonly loading = signal(true);

  ngOnInit(): void { this.load(); }

  private load(): void {
    this.loading.set(true);
    this.admin.policyChanges().subscribe({
      next: (r) => { this.rows.set(r.items); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  diff(c: PolicyChange) {
    const before = c.before || {}, after = c.proposed || {};
    return DIFF_FIELDS.map(([key, label]) => {
      const b = fmt(before[key]); const a = fmt(after[key]);
      return { key, label, before: b, after: a, changed: c.action === 'create' || b !== a };
    });
  }

  approve(c: PolicyChange): void {
    this.admin.approvePolicyChange(c.id).subscribe({
      next: () => { this.toast.ok('Change approved and applied.'); this.load(); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  reject(c: PolicyChange): void {
    const note = prompt('Reason for rejecting (optional):') ?? '';
    this.admin.rejectPolicyChange(c.id, note).subscribe({
      next: () => { this.toast.ok('Change rejected.'); this.load(); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }
}

function fmt(v: unknown): string {
  if (v === null || v === undefined || v === '') return '—';
  if (typeof v === 'boolean') return v ? 'yes' : 'no';
  return String(v);
}
