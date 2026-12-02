import { CommonModule } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { ActivatedRoute, Router, RouterModule } from '@angular/router';
import { AdminApiService } from '../../core/admin-api.service';
import { Group, Role } from '../../core/models';
import { ToastService } from '../../core/ui.service';

import { TranslatePipe } from '../../core/i18n.pipe';

@Component({
  selector: 'ag-group-detail',
  imports: [
    CommonModule, RouterModule, FormsModule, MatButtonModule, MatFormFieldModule,
    MatInputModule, MatCheckboxModule, MatProgressBarModule, MatTooltipModule,
    TranslatePipe,
  ],
  templateUrl: './group-detail.component.html',
  styleUrl: './group-detail.component.scss',
})
export class GroupDetailComponent implements OnInit {
  private admin = inject(AdminApiService);
  private route = inject(ActivatedRoute);
  private router = inject(Router);
  private toast = inject(ToastService);

  readonly group = signal<Group | null>(null);
  readonly roles = signal<Role[]>([]);
  readonly loading = signal(true);
  readonly notFound = signal(false);

  draft = { name: '', description: '', roleIds: [] as number[] };

  ngOnInit(): void {
    this.admin.allRoles().subscribe({ next: (r) => this.roles.set(r.items), error: () => undefined });
    this.route.paramMap.subscribe((p) => this.load(Number(p.get('id'))));
  }

  private load(id: number): void {
    this.loading.set(true);
    this.admin.getGroup(id).subscribe({
      next: (g) => {
        this.group.set(g);
        this.draft = {
          name: g.name, description: g.description,
          roleIds: g.roles.map((r) => r.id),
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

  toggleRole(id: number, checked: boolean): void {
    const set = new Set(this.draft.roleIds);
    checked ? set.add(id) : set.delete(id);
    this.draft.roleIds = [...set];
  }

  save(): void {
    const g = this.group();
    if (!g) return;
    this.admin.updateGroup(g.id, this.draft).subscribe({
      next: () => { this.toast.ok('Group updated.'); this.load(g.id); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  remove(): void {
    const g = this.group();
    if (!g) return;
    const warn = g.memberCount
      ? `Delete group “${g.key}”? Its ${g.memberCount} member(s) lose the roles it grants.`
      : `Delete group “${g.key}”?`;
    if (!confirm(warn)) return;
    this.admin.deleteGroup(g.id).subscribe({
      next: () => { this.toast.ok('Group deleted.'); this.router.navigate(['/groups']); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }
}
