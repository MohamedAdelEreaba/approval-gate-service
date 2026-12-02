import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { Page, PermissionInfo, Role } from '../../core/models';
import { ToastService } from '../../core/ui.service';
import {
  BoardView, PaginatorComponent, ViewToggleComponent,
} from '../../shared/board-controls.component';
import { PRESETS } from './presets';

import { TranslatePipe } from '../../core/i18n.pipe';
import { BulkButtonsComponent } from '../../shared/bulk-buttons.component';

@Component({
  selector: 'ag-roles',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatCheckboxModule, MatProgressBarModule, MatTooltipModule,
    ViewToggleComponent, PaginatorComponent,
    TranslatePipe, BulkButtonsComponent,
  ],
  templateUrl: './roles.component.html',
  styleUrl: './roles.component.scss',
})
export class RolesComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);
  private router = inject(Router);

  readonly presets = PRESETS;
  readonly page = signal<Page<Role> | null>(null);
  readonly catalogue = signal<PermissionInfo[]>([]);
  readonly loading = signal(true);
  readonly creating = signal(false);
  readonly view = signal<BoardView>('list');

  query = '';
  pageSize = 25;
  draft = { key: '', name: '', description: '', permissions: new Set<string>() };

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
    this.load();
  }

  load(page = 1): void {
    this.loading.set(true);
    this.admin.listRoles(this.query, page, this.pageSize).subscribe({
      next: (p) => { this.page.set(p); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  search(): void { this.load(1); }
  resize(size: number): void { this.pageSize = size; this.load(1); }
  open(r: Role): void { this.router.navigate(['/roles', r.id]); }

  startCreate(): void {
    this.draft = { key: '', name: '', description: '', permissions: new Set() };
    this.creating.set(true);
  }

  toggle(key: string, checked: boolean): void {
    checked ? this.draft.permissions.add(key) : this.draft.permissions.delete(key);
  }

  applyPreset(permissions: string[]): void {
    this.draft.permissions = new Set(permissions);
  }

  create(): void {
    this.admin.createRole({
      key: this.draft.key, name: this.draft.name,
      description: this.draft.description,
      permissions: [...this.draft.permissions],
    }).subscribe({
      next: (r) => {
        this.creating.set(false);
        this.toast.ok('Role created.');
        this.router.navigate(['/roles', r.id]);
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  remove(r: Role, event: Event): void {
    event.stopPropagation();
    if (!confirm(`Delete the role “${r.key}”? Everyone holding it loses those permissions.`)) return;
    this.admin.deleteRole(r.id).subscribe({
      next: () => { this.toast.ok('Role deleted.'); this.load(this.page()?.page); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  /** Roles that grant no permissions are a common misconfiguration — flag them. */
  isInert(r: Role): boolean { return r.permissions.length === 0; }

  describe(key: string): string {
    return this.catalogue().find((p) => p.key === key)?.description ?? key;
  }
}
