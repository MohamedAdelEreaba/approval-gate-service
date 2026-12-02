import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { Group, Role, UserRow } from '../../core/models';
import { AgoPipe } from '../../core/pipes';
import { ToastService } from '../../core/ui.service';

import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-user-detail',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatSelectModule, MatSlideToggleModule, MatProgressBarModule,
    MatTooltipModule, AgoPipe,
    TranslatePipe,
  ],
  templateUrl: './user-detail.component.html',
  styleUrl: './user-detail.component.scss',
})
export class UserDetailComponent implements OnInit {
  private admin = inject(AdminApiService);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private toast = inject(ToastService);

  readonly user = signal<UserRow | null>(null);
  readonly roles = signal<Role[]>([]);
  readonly groups = signal<Group[]>([]);
  readonly loading = signal(true);
  readonly notFound = signal(false);

  addRoleId: number | null = null;
  addGroupId: number | null = null;
  newPassword = '';

  ngOnInit(): void {
    this.route.paramMap.subscribe((p) => this.load(Number(p.get('id'))));
    this.admin.allRoles().subscribe({ next: (r) => this.roles.set(r.items), error: () => undefined });
    this.admin.allGroups().subscribe({ next: (r) => this.groups.set(r.items), error: () => undefined });
  }

  private load(id: number): void {
    this.loading.set(true);
    this.admin.getUser(id).subscribe({
      next: (u) => { this.user.set(u); this.loading.set(false); },
      error: (err) => {
        this.loading.set(false);
        if (err?.status === 404) this.notFound.set(true);
        else this.toast.error(this.toast.fromError(err));
      },
    });
  }

  saveProfile(u: UserRow): void {
    this.admin.updateUser(u.id, {
      displayName: u.displayName, email: u.email, isActive: u.isActive,
    }).subscribe({
      next: (updated) => { this.user.set(updated); this.toast.ok('Saved.'); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  addRole(u: UserRow): void {
    if (!this.addRoleId) return;
    this.admin.addUserRole(u.id, this.addRoleId).subscribe({
      next: (full) => { this.user.set(full); this.addRoleId = null; this.toast.ok('Role assigned.'); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  removeRole(u: UserRow, roleId: number): void {
    this.admin.removeUserRole(u.id, roleId).subscribe({
      next: (full) => { this.user.set(full); this.toast.ok('Role removed.'); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  addGroup(u: UserRow): void {
    if (!this.addGroupId) return;
    this.admin.addUserGroup(u.id, this.addGroupId).subscribe({
      next: (full) => { this.user.set(full); this.addGroupId = null; this.toast.ok('Added to group.'); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  removeGroup(u: UserRow, groupId: number): void {
    this.admin.removeUserGroup(u.id, groupId).subscribe({
      next: (full) => { this.user.set(full); this.toast.ok('Removed from group.'); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  setPassword(u: UserRow): void {
    if (!this.newPassword) return;
    this.admin.setPassword(u.id, this.newPassword).subscribe({
      next: () => { this.newPassword = ''; this.toast.ok('Password set.'); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  logoutEverywhere(u: UserRow): void {
    if (!confirm(`Sign ${u.username} out of every session right now?`)) return;
    this.admin.logoutEverywhere(u.id).subscribe({
      next: () => this.toast.ok(`All of ${u.username}'s sessions were revoked.`),
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  remove(u: UserRow): void {
    if (!confirm(`Delete ${u.username}? Their past decisions stay in the audit trail.`)) return;
    this.admin.deleteUser(u.id).subscribe({
      next: () => { this.toast.ok('User deleted.'); this.router.navigate(['/users']); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }
}
