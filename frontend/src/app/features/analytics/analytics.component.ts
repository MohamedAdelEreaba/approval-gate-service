import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AdminApiService } from '../../core/admin-api.service';
import { Analytics } from '../../core/models';
import { DurationPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';
import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-analytics',
  imports: [
    CommonModule, MatButtonModule, MatProgressBarModule, MatTooltipModule, DurationPipe,
    TranslatePipe,
  ],
  templateUrl: './analytics.component.html',
  styleUrl: './analytics.component.scss',
})
export class AnalyticsComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);

  readonly data = signal<Analytics | null>(null);
  readonly loading = signal(true);
  readonly days = signal(30);
  readonly ranges = [7, 30, 90];

  /** Scale the trend bars to the busiest day so the tallest fills the track. */
  readonly trendMax = computed(() =>
    Math.max(1, ...(this.data()?.trend ?? []).map((t) => t.count)));

  /** Widest policy total → drives the horizontal bar widths. */
  readonly policyMax = computed(() =>
    Math.max(1, ...(this.data()?.byPolicy ?? []).map((p) => p.total)));

  readonly approverMax = computed(() =>
    Math.max(1, ...(this.data()?.byApprover ?? []).map((a) => a.approved + a.rejected)));

  ngOnInit(): void { this.load(); }

  setRange(d: number): void { this.days.set(d); this.load(); }

  private load(): void {
    this.loading.set(true);
    this.admin.analytics(this.days()).subscribe({
      next: (a) => { this.data.set(a); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  /** "2026-07-20" → "Jul 20" for compact axis labels. */
  dayLabel(iso: string): string {
    const d = new Date(iso + 'T00:00:00');
    return Number.isNaN(d.getTime()) ? iso
      : d.toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  }

  barHeight(count: number): number {
    return Math.round((count / this.trendMax()) * 100);
  }
}
