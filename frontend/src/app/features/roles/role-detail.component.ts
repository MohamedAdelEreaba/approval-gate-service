import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { PermissionInfo, Role } from '../../core/models';
import { ToastService } from '../../core/ui.service';
import { PRESETS } from './presets';

import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-role-detail',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatCheckboxModule, MatProgressBarModule, MatTooltipModule,
    TranslatePipe,
  ],
  templateUrl: './role-detail.component.html',
  styleUrl: './role-detail.component.scss',
})
export class RoleDetailComponent implements OnInit {
  private admin = inject(AdminApiService);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private toast = inject(ToastService);

  readonly presets = PRESETS;
  readonly role = signal<Role | null>(null);
  readonly catalogue = signal<PermissionInfo[]>([]);
  readonly loading = signal(true);
  readonly notFound = signal(false);

  draft = { name: '', description: '', permissions: new Set<string>() };

  readonly grouped = computed(() => {
    const out = new Map<string, PermissionInfo[]>();
    for (const p of this.catalogue()) {
      const list = out.get(p.group) ?? [];
      list.push(p);
      out.set(p.group, list);
    }
    return [...out.entries()].map(([group, items]) => ({ group, items }));
  });

  ngOnInit(): void {
    this.admin.permissionCatalogue().subscribe({
      next: (r) => this.catalogue.set(r.items),
      error: () => undefined,
    });
    this.route.paramMap.subscribe((p) => this.load(Number(p.get('id'))));
  }

  private load(id: number): void {
    this.loading.set(true);
    this.admin.getRole(id).subscribe({
      next: (r) => {
        this.role.set(r);
        this.draft = {
          name: r.name, description: r.description,
          permissions: new Set(r.permissions),
        };
        this.loading.set(false);
      },
      error: (err) => {
        this.loading.set(false);
        if (err?.status === 404) this.notFound.set(true);
        else this.toast.error(this.toast.fromError(err));
      },
    });
  }

  toggle(key: string, checked: boolean): void {
    checked ? this.draft.permissions.add(key) : this.draft.permissions.delete(key);
  }

  applyPreset(permissions: string[]): void {
    this.draft.permissions = new Set(permissions);
  }

  save(): void {
    const r = this.role();
    if (!r) return;
    this.admin.updateRole(r.id, {
      name: this.draft.name,
      description: this.draft.description,
      permissions: [...this.draft.permissions],
    }).subscribe({
      next: () => { this.toast.ok('Role updated.'); this.load(r.id); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  remove(): void {
    const r = this.role();
    if (!r) return;
    if (!confirm(`Delete the role “${r.key}”? Everyone holding it loses those permissions.`)) return;
    this.admin.deleteRole(r.id).subscribe({
      next: () => { this.toast.ok('Role deleted.'); this.router.navigate(['/roles']); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  describe(key: string): string {
    return this.catalogue().find((p) => p.key === key)?.description ?? key;
  }
}
