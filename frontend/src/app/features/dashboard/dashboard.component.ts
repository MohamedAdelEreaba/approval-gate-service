import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { ApiService } from '../../core/api.service';
import { MetricsSummary, Run } from '../../core/models';
import { AgoPipe, DurationPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';
import { StageTrackComponent } from '../../shared/stage-track.component';
import { StatusChipComponent } from '../../shared/status-chip.component';

import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-dashboard',
  imports: [
    CommonModule, RouterModule, MatButtonModule, MatProgressBarModule,
    StatusChipComponent, StageTrackComponent, AgoPipe, DurationPipe, TranslatePipe,
  ],
  templateUrl: './dashboard.component.html',
  styleUrl: './dashboard.component.scss',
})
export class DashboardComponent implements OnInit {
  private admin = inject(AdminApiService);
  private api = inject(ApiService);
  private toast = inject(ToastService);

  readonly metrics = signal<MetricsSummary | null>(null);
  readonly recent = signal<Run[]>([]);
  readonly loading = signal(true);

  readonly total = computed(() => {
    const m = this.metrics();
    if (!m) return 0;
    return Object.values(m.byStatus).reduce((a, b) => a + b, 0);
  });

  /** Status split as percentages, for the stacked bar. */
  readonly split = computed(() => {
    const m = this.metrics();
    const t = this.total();
    if (!m || !t) return [];
    return (['pending', 'approved', 'rejected', 'expired', 'canceled'] as const)
      .map((k) => ({ key: k, count: m.byStatus[k] ?? 0, pct: ((m.byStatus[k] ?? 0) / t) * 100 }))
      .filter((s) => s.count > 0);
  });

  ngOnInit(): void {
    this.admin.metrics().subscribe({
      next: (m) => { this.metrics.set(m); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
    this.api.listRuns({ status: 'pending', pageSize: 6 }).subscribe({
      next: (p) => this.recent.set(p.items),
      error: () => undefined,
    });
  }
}
