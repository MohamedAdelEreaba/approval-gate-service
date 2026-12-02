import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { AdminApiService } from '../../core/admin-api.service';
import { DelegationView } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';
import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-delegations',
  imports: [
    CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatInputModule,
    MatSelectModule, MatProgressBarModule, AgoPipe, TranslatePipe,
  ],
  templateUrl: './delegations.component.html',
  styleUrl: './delegations.component.scss',
})
export class DelegationsComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);

  readonly view = signal<DelegationView | null>(null);
  readonly loading = signal(true);

  form = { delegateId: null as number | null, endsAt: '', note: '' };

  ngOnInit(): void { this.load(); }

  load(): void {
    this.loading.set(true);
    this.admin.delegations().subscribe({
      next: (v) => { this.view.set(v); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  create(): void {
    if (!this.form.delegateId) {
      this.toast.error('Pick who to delegate to.');
      return;
    }
    this.admin.createDelegation(this.form.delegateId, this.form.endsAt || null, this.form.note)
      .subscribe({
        next: () => {
          this.form = { delegateId: null, endsAt: '', note: '' };
          this.toast.ok('Delegation created.');
          this.load();
        },
        error: (err) => this.toast.error(this.toast.fromError(err)),
      });
  }

  revoke(id: number): void {
    if (!confirm('Revoke this delegation?')) return;
    this.admin.revokeDelegation(id).subscribe({
      next: () => { this.toast.ok('Delegation revoked.'); this.load(); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }
}
