import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { AdminApiService } from '../../core/admin-api.service';
import { AuthService } from '../../core/auth.service';
import { FreezeWindow } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';

@Component({
  selector: 'ag-freeze',
  imports: [
    CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatInputModule,
    MatProgressBarModule, AgoPipe,
  ],
  template: `
  <div class="ag-page">
    <div class="ag-page-head">
      <div>
        <h1>Change freezes</h1>
        <p>Release blackout windows. While a freeze is active and matches a build's
          environment, approvals for that build are paused until it lifts.</p>
      </div>
      <button mat-flat-button color="primary" (click)="creating.set(!creating())">
        <span class="material-symbols-outlined">ac_unit</span> New freeze
      </button>
    </div>

    @if (creating()) {
      <div class="ag-card block">
        <div class="fields">
          <mat-form-field appearance="outline">
            <mat-label>Name</mat-label>
            <input matInput [(ngModel)]="draft.name" placeholder="Year-end freeze" />
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Environment pattern</mat-label>
            <input matInput [(ngModel)]="draft.environmentPattern" placeholder="*" />
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Starts</mat-label>
            <input matInput type="datetime-local" [(ngModel)]="draft.startsAt" />
          </mat-form-field>
          <mat-form-field appearance="outline">
            <mat-label>Ends</mat-label>
            <input matInput type="datetime-local" [(ngModel)]="draft.endsAt" />
          </mat-form-field>
          <mat-form-field appearance="outline" class="span2">
            <mat-label>Reason</mat-label>
            <input matInput [(ngModel)]="draft.reason" placeholder="Holiday / release freeze" />
          </mat-form-field>
        </div>
        <div class="ag-row">
          <button mat-flat-button color="primary" (click)="create()">Create</button>
          <button mat-button (click)="creating.set(false)">Cancel</button>
        </div>
      </div>
    }

    @if (loading()) { <mat-progress-bar mode="indeterminate"></mat-progress-bar> }

    @if (!loading() && rows().length === 0) {
      <div class="ag-empty"><span class="material-symbols-outlined">ac_unit</span>
        <p>No change freezes. The gate is open on the normal schedule.</p></div>
    }

    @for (f of rows(); track f.id) {
      <div class="ag-card freeze" [class.on]="f.active">
        <div class="f-main">
          <div class="f-title">
            <b>{{ f.name }}</b>
            @if (f.active) { <span class="ag-chip rejected">active now</span> }
            @else { <span class="ag-chip">scheduled</span> }
            <span class="ag-chip info">{{ f.environmentPattern }}</span>
          </div>
          <div class="f-meta ag-muted">
            {{ f.startsAt | ago }} → {{ f.endsAt ? (f.endsAt | ago) : 'open-ended' }}
            @if (f.reason) { · {{ f.reason }} }
            · by {{ f.createdBy }}
          </div>
        </div>
        <div class="f-actions">
          <button mat-stroked-button (click)="toggle(f)">{{ f.enabled ? 'Disable' : 'Enable' }}</button>
          <button mat-icon-button class="danger" (click)="remove(f)" aria-label="Delete">
            <span class="material-symbols-outlined">delete</span>
          </button>
        </div>
      </div>
    }
  </div>
  `,
  styles: [`
    .block { margin-bottom: 16px; }
    .fields { display: grid; gap: 12px; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); }
    .fields .span2 { grid-column: span 2; }
    .freeze { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 14px 18px; margin-bottom: 10px; }
    .freeze.on { border-color: color-mix(in srgb, var(--ag-danger) 45%, var(--ag-border)); }
    .f-title { display: flex; align-items: center; gap: 8px; }
    .f-title b { font-size: .95rem; }
    .f-meta { font-size: .82rem; margin-top: 4px; }
    .f-actions { display: flex; align-items: center; gap: 6px; }
    .danger { color: var(--ag-danger); }
  `],
})
export class FreezeComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);
  auth = inject(AuthService);

  readonly rows = signal<FreezeWindow[]>([]);
  readonly loading = signal(true);
  readonly creating = signal(false);
  draft: Partial<FreezeWindow> = { environmentPattern: '*' };

  ngOnInit(): void { this.load(); }

  private load(): void {
    this.loading.set(true);
    this.admin.freezes().subscribe({
      next: (r) => { this.rows.set(r.items); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  create(): void {
    this.admin.createFreeze(this.draft).subscribe({
      next: () => { this.toast.ok('Change freeze declared.'); this.creating.set(false);
        this.draft = { environmentPattern: '*' }; this.load(); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  toggle(f: FreezeWindow): void {
    this.admin.updateFreeze(f.id, { ...f, enabled: !f.enabled }).subscribe({
      next: () => this.load(),
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  remove(f: FreezeWindow): void {
    if (!confirm(`Remove change freeze “${f.name}”?`)) return;
    this.admin.deleteFreeze(f.id).subscribe({
      next: () => { this.toast.ok('Removed.'); this.load(); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }
}
