import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { Group, Page, Role } from '../../core/models';
import { ToastService } from '../../core/ui.service';
import {
  BoardView, PaginatorComponent, ViewToggleComponent,
} from '../../shared/board-controls.component';

import { TranslatePipe } from '../../core/i18n.pipe';
import { BulkButtonsComponent } from '../../shared/bulk-buttons.component';

@Component({
  selector: 'ag-groups',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatCheckboxModule, MatProgressBarModule, MatTooltipModule,
    ViewToggleComponent, PaginatorComponent,
    TranslatePipe, BulkButtonsComponent,
  ],
  templateUrl: './groups.component.html',
  styleUrl: './groups.component.scss',
})
export class GroupsComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);
  private router = inject(Router);

  readonly page = signal<Page<Group> | null>(null);
  readonly roles = signal<Role[]>([]);
  readonly loading = signal(true);
  readonly creating = signal(false);
  readonly view = signal<BoardView>('list');

  query = '';
  pageSize = 25;
  draft = { key: '', name: '', description: '', roleIds: [] as number[] };

  ngOnInit(): void {
    this.load();
    this.admin.allRoles().subscribe({ next: (r) => this.roles.set(r.items), error: () => undefined });
  }

  load(page = 1): void {
    this.loading.set(true);
    this.admin.listGroups(this.query, page, this.pageSize).subscribe({
      next: (p) => { this.page.set(p); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  search(): void { this.load(1); }
  resize(size: number): void { this.pageSize = size; this.load(1); }
  open(g: Group): void { this.router.navigate(['/groups', g.id]); }

  startCreate(): void {
    this.draft = { key: '', name: '', description: '', roleIds: [] };
    this.creating.set(true);
  }

  toggleRole(id: number, checked: boolean): void {
    const set = new Set(this.draft.roleIds);
    checked ? set.add(id) : set.delete(id);
    this.draft.roleIds = [...set];
  }

  create(): void {
    this.admin.createGroup(this.draft).subscribe({
      next: (g) => {
        this.creating.set(false);
        this.toast.ok('Group created.');
        this.router.navigate(['/groups', g.id]);
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  remove(g: Group, event: Event): void {
    event.stopPropagation();
    const warn = g.memberCount
      ? `Delete group “${g.key}”? Its ${g.memberCount} member(s) lose the roles it grants.`
      : `Delete group “${g.key}”?`;
    if (!confirm(warn)) return;
    this.admin.deleteGroup(g.id).subscribe({
      next: () => { this.toast.ok('Group deleted.'); this.load(this.page()?.page); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  /** A group with no roles is a common misconfiguration — it grants nothing. */
  isInert(g: Group): boolean { return g.roles.length === 0; }
}
