import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatTooltipModule } from '@angular/material/tooltip';
import { Router, RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { AuthService } from '../../core/auth.service';
import { Group, Page, Role, UserRow } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';
import {
  BoardView, PaginatorComponent, ViewToggleComponent,
} from '../../shared/board-controls.component';

import { TranslatePipe } from '../../core/i18n.pipe';
import { BulkButtonsComponent } from '../../shared/bulk-buttons.component';

@Component({
  selector: 'ag-users',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatSelectModule, MatProgressBarModule, MatTooltipModule,
    AgoPipe, ViewToggleComponent, PaginatorComponent,
    TranslatePipe, BulkButtonsComponent,
  ],
  templateUrl: './users.component.html',
  styleUrl: './users.component.scss',
})
export class UsersComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);
  private router = inject(Router);
  auth = inject(AuthService);

  readonly page = signal<Page<UserRow> | null>(null);
  readonly roles = signal<Role[]>([]);
  readonly groups = signal<Group[]>([]);
  readonly loading = signal(true);
  readonly creating = signal(false);
  readonly syncing = signal(false);
  readonly view = signal<BoardView>('list');

  query = '';
  pageSize = 25;
  newUser = {
    username: '', displayName: '', email: '', password: '',
    roleIds: [] as number[], groupIds: [] as number[],
  };

  ngOnInit(): void {
    this.load();
    this.admin.allRoles().subscribe({ next: (r) => this.roles.set(r.items), error: () => undefined });
    this.admin.allGroups().subscribe({ next: (r) => this.groups.set(r.items), error: () => undefined });
  }

  load(page = 1): void {
    this.loading.set(true);
    this.admin.listUsers(this.query, page, this.pageSize).subscribe({
      next: (p) => { this.page.set(p); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  search(): void { this.load(1); }

  resize(size: number): void {
    this.pageSize = size;
    this.load(1);
  }

  open(u: UserRow): void { this.router.navigate(['/users', u.id]); }

  create(): void {
    if (!this.newUser.username.trim() || !this.newUser.password) {
      this.toast.error('A local user needs a username and a password.');
      return;
    }
    this.admin.createUser(this.newUser).subscribe({
      next: (u) => {
        this.creating.set(false);
        this.newUser = { username: '', displayName: '', email: '', password: '',
                         roleIds: [], groupIds: [] };
        this.toast.ok(`Created local user “${u.username}”.`);
        this.load();
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  keycloakSync(): void {
    this.syncing.set(true);
    this.admin.keycloakSync().subscribe({
      next: (r) => { this.syncing.set(false); this.toast.ok(r.message); this.load(); },
      error: (err) => { this.syncing.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  initials(u: UserRow): string {
    const name = u.displayName || u.username || '?';
    return name.split(/\s+/).slice(0, 2).map((p) => p[0]?.toUpperCase() ?? '').join('') || '?';
  }
}
