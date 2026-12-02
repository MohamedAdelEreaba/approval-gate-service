import { CommonModule } from '@angular/common';
import {
  Component, OnDestroy, OnInit, computed, inject, signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { P, Page, Run } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';
import { TranslatePipe } from '../../core/i18n.pipe';
import { StageTrackComponent } from '../../shared/stage-track.component';
import { StatusChipComponent } from '../../shared/status-chip.component';
import {
  BoardView, PaginatorComponent, ViewToggleComponent,
} from '../../shared/board-controls.component';

const STATUSES = [
  { key: 'pending', label: 'status.pending' },
  { key: 'approved', label: 'status.approved' },
  { key: 'rejected', label: 'status.rejected' },
  { key: 'expired', label: 'status.expired' },
  { key: 'all', label: 'status.all' },
];

@Component({
  selector: 'ag-queue',
  imports: [
    CommonModule, RouterModule, MatButtonModule, MatProgressBarModule,
    MatCheckboxModule, MatTooltipModule, StatusChipComponent, StageTrackComponent,
    AgoPipe, TranslatePipe, ViewToggleComponent, PaginatorComponent,
  ],
  templateUrl: './queue.component.html',
  styleUrl: './queue.component.scss',
})
export class QueueComponent implements OnInit, OnDestroy {
  private api = inject(ApiService);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private toast = inject(ToastService);
  auth = inject(AuthService);

  readonly P = P;
  readonly statuses = STATUSES;
  readonly loading = signal(true);
  readonly page = signal<Page<Run> | null>(null);
  readonly status = signal('pending');
  readonly environment = signal('');
  readonly pageNo = signal(1);
  readonly view = signal<BoardView>('grid');
  pageSize = 25;

  // My-approvals inbox: only builds awaiting *my* decision, unpaginated.
  readonly mineOnly = signal(false);
  readonly mineRuns = signal<Run[]>([]);

  // Bulk selection.
  readonly selected = signal<Set<number>>(new Set());
  readonly bulkBusy = signal(false);

  private es?: EventSource;

  readonly environments = computed(() => this.auth.config()?.environments ?? []);
  readonly runs = computed(() => this.mineOnly() ? this.mineRuns() : (this.page()?.items ?? []));
  readonly canApprove = computed(() => this.auth.can(P.RUN_APPROVE));
  readonly selectable = computed(() => this.canApprove() || this.auth.can(P.RUN_CANCEL));
  private readonly actionableIds = computed(() => this.runs().filter((r) => r.actionable).map((r) => r.id));
  readonly allSelected = computed(() => {
    const ids = this.actionableIds();
    return ids.length > 0 && ids.every((id) => this.selected().has(id));
  });
  readonly someSelected = computed(() => this.selected().size > 0 && !this.allSelected());

  ngOnInit(): void {
    this.route.queryParamMap.subscribe((q) => {
      this.status.set(q.get('status') || 'pending');
      this.environment.set(q.get('environment') || '');
      this.pageNo.set(Number(q.get('page')) || 1);
      this.mineOnly.set(q.get('mine') === '1');
      this.selected.set(new Set());
      this.load();
    });
    this.openStream();
  }

  ngOnDestroy(): void {
    this.es?.close();
  }

  /** Live updates: when a build arrives, refresh the current view in place. */
  private openStream(): void {
    if (!this.auth.can(P.QUEUE_VIEW)) return;
    try {
      this.es = new EventSource('/api/stream');
      this.es.onmessage = () => this.load();     // any delta → reload current page
      this.es.onerror = () => { /* browser auto-reconnects */ };
    } catch { /* SSE unavailable — the manual refresh still works */ }
  }

  private load(): void {
    this.loading.set(true);
    if (this.mineOnly()) {
      this.api.myRuns().subscribe({
        next: (r) => { this.mineRuns.set(r.items); this.loading.set(false); },
        error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
      });
      return;
    }
    const status = this.status() === 'all' ? '' : this.status();
    this.api.listRuns({ status, environment: this.environment(),
                       page: this.pageNo(), pageSize: this.pageSize })
      .subscribe({
        next: (p) => { this.page.set(p); this.loading.set(false); },
        error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
      });
  }

  private navigate(params: Record<string, string | number | null>): void {
    this.router.navigate([], {
      relativeTo: this.route,
      queryParams: {
        status: this.status(), environment: this.environment() || null,
        page: 1, mine: this.mineOnly() ? 1 : null, ...params,
      },
      queryParamsHandling: 'merge',
    });
  }

  setStatus(key: string): void { this.navigate({ status: key, page: 1 }); }
  setEnv(env: string): void { this.navigate({ environment: env || null, page: 1 }); }
  goPage(n: number): void { this.navigate({ page: n }); }
  toggleMine(): void { this.navigate({ mine: this.mineOnly() ? null : 1, page: 1 }); }

  resize(size: number): void {
    this.pageSize = size;
    this.navigate({ page: 1 });
  }

  open(run: Run): void { this.router.navigate(['/runs', run.id]); }

  // ---- selection --------------------------------------------------------
  isSelected(id: number): boolean { return this.selected().has(id); }

  toggle(id: number, on: boolean): void {
    const set = new Set(this.selected());
    on ? set.add(id) : set.delete(id);
    this.selected.set(set);
  }

  toggleAll(on: boolean): void {
    this.selected.set(on ? new Set(this.runs().filter((r) => r.actionable).map((r) => r.id)) : new Set());
  }

  bulk(action: 'approve' | 'reject' | 'cancel'): void {
    const ids = [...this.selected()];
    if (!ids.length) return;
    if (action !== 'approve'
        && !confirm(`${action[0].toUpperCase() + action.slice(1)} ${ids.length} build(s)?`)) return;
    this.bulkBusy.set(true);
    this.api.bulk(action, ids).subscribe({
      next: (res) => {
        this.bulkBusy.set(false);
        this.selected.set(new Set());
        this.toast.ok(`${res.applied} of ${res.total} ${action}d.`);
        this.load();
      },
      error: (err) => { this.bulkBusy.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }
}
