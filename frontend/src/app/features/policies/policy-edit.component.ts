import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { Policy, Role, Stage } from '../../core/models';
import { ToastService } from '../../core/ui.service';

const DAYS = [
  { v: '0', l: 'Mon' }, { v: '1', l: 'Tue' }, { v: '2', l: 'Wed' }, { v: '3', l: 'Thu' },
  { v: '4', l: 'Fri' }, { v: '5', l: 'Sat' }, { v: '6', l: 'Sun' },
];

import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-policy-edit',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatSelectModule, MatSlideToggleModule, MatCheckboxModule,
    MatProgressBarModule, MatTooltipModule,
    TranslatePipe,
  ],
  templateUrl: './policy-edit.component.html',
  styleUrl: './policy-edit.component.scss',
})
export class PolicyEditComponent implements OnInit {
  private admin = inject(AdminApiService);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private toast = inject(ToastService);

  readonly days = DAYS;
  readonly policy = signal<Policy | null>(null);
  readonly roles = signal<Role[]>([]);
  readonly environments = signal<string[]>([]);
  readonly loading = signal(true);
  readonly saving = signal(false);

  /** Editable copy; saved explicitly so a half-typed pattern never hits the API. */
  draft: Policy | null = null;
  selectedDays = new Set<string>();
  newStage = { name: '', approverRole: '', minApprovals: 1, instructions: '' };

  ngOnInit(): void {
    this.route.paramMap.subscribe((p) => this.load(Number(p.get('id'))));
    this.admin.listRoles().subscribe({
      next: (r) => this.roles.set(r.items),
      error: () => undefined,
    });
    this.admin.listPolicies().subscribe({
      next: (r) => this.environments.set(r.environments),
      error: () => undefined,
    });
  }

  private load(id: number): void {
    this.loading.set(true);
    this.admin.getPolicy(id).subscribe({
      next: (p) => this.absorb(p),
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  private absorb(p: Policy): void {
    this.policy.set(p);
    // Nested objects get their own copies so ngModel edits don't mutate the signal.
    const cb = p.callbackConfig || ({} as Policy['callbackConfig']);
    this.draft = {
      ...p,
      autoApprove: { ...(p.autoApprove || {}) },
      callbackConfig: {
        url: cb.url || '', method: cb.method || 'POST',
        headers: (cb.headers || []).map((h) => ({ ...h })),
        payload: cb.payload || '', authType: cb.authType || 'none',
        username: cb.username || '', passwordSet: cb.passwordSet, tokenSet: cb.tokenSet,
        password: '', token: '',
      },
    };
    this.selectedDays = new Set((p.windowDays || '').split(',').map((d) => d.trim()).filter(Boolean));
    this.loading.set(false);
  }

  addHeader(): void {
    this.draft?.callbackConfig.headers.push({ key: '', value: '' });
  }
  removeHeader(i: number): void {
    this.draft?.callbackConfig.headers.splice(i, 1);
  }

  toggleDay(v: string, checked: boolean): void {
    checked ? this.selectedDays.add(v) : this.selectedDays.delete(v);
  }

  save(): void {
    const d = this.draft;
    if (!d || this.saving()) return;
    this.saving.set(true);
    const body = { ...d, windowDays: [...this.selectedDays].sort().join(',') };
    this.admin.updatePolicy(d.id, body).subscribe({
      next: (p) => {
        this.saving.set(false);
        this.absorb(p);
        this.toast.ok('Policy saved. Builds already queued keep the stages they arrived with.');
      },
      error: (err) => { this.saving.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  addStage(): void {
    const p = this.policy();
    if (!p || !this.newStage.approverRole.trim()) {
      this.toast.error('A stage needs an approver role.');
      return;
    }
    this.admin.addStage(p.id, this.newStage).subscribe({
      next: (updated) => {
        this.absorb(updated);
        this.newStage = { name: '', approverRole: '', minApprovals: 1, instructions: '' };
        this.toast.ok('Stage added.');
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  saveStage(s: Stage): void {
    const p = this.policy();
    if (!p) return;
    this.admin.updateStage(p.id, s.id, s).subscribe({
      next: (updated) => { this.absorb(updated); this.toast.ok(`Stage “${s.name}” saved.`); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  move(s: Stage, direction: 'up' | 'down'): void {
    const p = this.policy();
    if (!p) return;
    this.admin.moveStage(p.id, s.id, direction).subscribe({
      next: (updated) => this.absorb(updated),
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  removeStage(s: Stage): void {
    const p = this.policy();
    if (!p || !confirm(`Remove stage “${s.name}”?`)) return;
    this.admin.deleteStage(p.id, s.id).subscribe({
      next: (updated) => { this.absorb(updated); this.toast.ok('Stage removed.'); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  remove(): void {
    const p = this.policy();
    if (!p || !confirm(`Delete policy “${p.key}”?`)) return;
    this.admin.deletePolicy(p.id).subscribe({
      next: () => { this.toast.ok('Policy deleted.'); this.router.navigate(['/policies']); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  /** Warn when a stage names a role that matches nothing — the silent-typo trap.
   *  With no administrative override, such a stage is unclearable by ANYONE. */
  roleKnown(name: string): boolean {
    const wanted = (name || '').trim().toLowerCase().replace(/^\/+|\/+$/g, '');
    if (!wanted) return false;
    const leaf = wanted.split('/').pop() ?? wanted;
    return this.roles().some((r) => {
      const k = r.key.toLowerCase();
      return k === wanted || k === leaf || (k.split('/').pop() ?? k) === leaf;
    });
  }

  /** A role with no run.approve can never clear the stage it is named on. */
  roleCanApprove(name: string): boolean {
    const role = this.roles().find((r) => r.key.toLowerCase() === (name || '').toLowerCase());
    return !role || role.permissions.includes('run.approve');
  }
}
