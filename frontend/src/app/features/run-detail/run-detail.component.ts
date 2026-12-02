import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTabsModule } from '@angular/material/tabs';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { ApiService } from '../../core/api.service';
import { AuthService } from '../../core/auth.service';
import { P, Run, RunComment } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';
import { TranslatePipe } from '../../core/i18n.pipe';
import { StatusChipComponent } from '../../shared/status-chip.component';

@Component({
  selector: 'ag-run-detail',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatProgressBarModule, MatTabsModule, MatTooltipModule,
    StatusChipComponent, AgoPipe, TranslatePipe,
  ],
  templateUrl: './run-detail.component.html',
  styleUrl: './run-detail.component.scss',
})
export class RunDetailComponent implements OnInit {
  private api = inject(ApiService);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private toast = inject(ToastService);
  auth = inject(AuthService);

  readonly P = P;
  readonly run = signal<Run | null>(null);
  readonly loading = signal(true);
  readonly acting = signal(false);
  readonly notFound = signal(false);
  note = '';
  eligibilityReason = signal('');
  readonly comments = signal<RunComment[]>([]);
  newComment = '';

  ngOnInit(): void {
    this.route.paramMap.subscribe((p) => this.load(Number(p.get('id'))));
  }

  private load(id: number): void {
    this.loading.set(true);
    this.api.comments(id).subscribe({
      next: (r) => this.comments.set(r.items),
      error: () => undefined,
    });
    this.api.getRun(id).subscribe({
      next: (r) => {
        this.run.set(r);
        this.loading.set(false);
        if (r.status === 'pending' && !r.actionable) {
          this.api.eligibility(id).subscribe({
            next: (e) => this.eligibilityReason.set(e.reason),
            error: () => undefined,
          });
        }
      },
      error: (err) => {
        this.loading.set(false);
        if (err?.status === 404) this.notFound.set(true);
        else this.toast.error(this.toast.fromError(err));
      },
    });
  }

  decide(action: 'approve' | 'reject'): void {
    const r = this.run();
    if (!r || this.acting()) return;
    if (action === 'reject' && !confirm('Reject this build? Its gate fails immediately in Azure DevOps.')) return;
    this.acting.set(true);
    this.api.decide(r.id, action, this.note).subscribe({
      next: (res) => {
        this.acting.set(false);
        this.note = '';
        this.run.set(res.run);
        this.toast.ok(res.message);
      },
      error: (err) => { this.acting.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  cancel(): void {
    const r = this.run();
    if (!r) return;
    if (!confirm('Cancel this run and fail its gate? This cannot be undone.')) return;
    this.acting.set(true);
    this.api.cancel(r.id, this.note).subscribe({
      next: (res) => {
        this.acting.set(false);
        this.toast.ok(res.message);
        this.load(r.id);
      },
      error: (err) => { this.acting.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  retryCallback(): void {
    const r = this.run();
    if (!r) return;
    this.acting.set(true);
    this.api.retryCallback(r.id).subscribe({
      next: (res) => {
        this.acting.set(false);
        res.ok ? this.toast.ok('Callback delivered.') : this.toast.error(res.detail);
        this.load(r.id);
      },
      error: (err) => { this.acting.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  postComment(): void {
    const r = this.run();
    const text = this.newComment.trim();
    if (!r || !text) return;
    this.api.addComment(r.id, text).subscribe({
      next: (c) => { this.comments.update((list) => [...list, c]); this.newComment = ''; },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  back(): void { this.router.navigate(['/queue']); }
}
