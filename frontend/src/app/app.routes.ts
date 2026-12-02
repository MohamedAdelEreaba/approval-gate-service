import { inject } from '@angular/core';
import { Routes, Router } from '@angular/router';
import { AuthService } from './core/auth.service';
import { authGuard, landingFor, permissionGuard } from './core/guards';
import { P } from './core/models';
import { ShellComponent } from './shell/shell.component';

export const routes: Routes = [
  {
    path: 'login',
    loadComponent: () => import('./features/login/login.component').then((m) => m.LoginComponent),
    title: 'Sign in — Approval Gate',
  },
  {
    path: 'forgot',
    loadComponent: () =>
      import('./features/account/forgot.component').then((m) => m.ForgotComponent),
    title: 'Forgot password — Approval Gate',
  },
  {
    path: 'reset',
    loadComponent: () =>
      import('./features/account/reset.component').then((m) => m.ResetComponent),
    title: 'Reset password — Approval Gate',
  },
  {
    path: '',
    component: ShellComponent,
    canActivate: [authGuard],
    children: [
      // No fixed home: send people to the first page their roles allow.
      {
        path: '',
        pathMatch: 'full',
        canActivate: [() => inject(Router).createUrlTree([landingFor(inject(AuthService))])],
        children: [],
      },
      {
        path: 'queue',
        canActivate: [permissionGuard(P.QUEUE_VIEW)],
        loadComponent: () => import('./features/queue/queue.component').then((m) => m.QueueComponent),
        title: 'Queue — Approval Gate',
      },
      {
        path: 'dashboard',
        canActivate: [permissionGuard(P.DASHBOARD_VIEW)],
        loadComponent: () =>
          import('./features/dashboard/dashboard.component').then((m) => m.DashboardComponent),
        title: 'Dashboard — Approval Gate',
      },
      {
        path: 'analytics',
        canActivate: [permissionGuard(P.DASHBOARD_VIEW)],
        loadComponent: () =>
          import('./features/analytics/analytics.component').then((m) => m.AnalyticsComponent),
        title: 'Analytics — Approval Gate',
      },
      {
        path: 'tokens',
        loadComponent: () =>
          import('./features/tokens/tokens.component').then((m) => m.TokensComponent),
        title: 'API tokens — Approval Gate',
      },
      {
        path: 'runs/:id',
        canActivate: [permissionGuard(P.QUEUE_VIEW)],
        loadComponent: () =>
          import('./features/run-detail/run-detail.component').then((m) => m.RunDetailComponent),
        title: 'Build — Approval Gate',
      },
      {
        path: 'policies',
        canActivate: [permissionGuard(P.POLICY_MANAGE)],
        loadComponent: () =>
          import('./features/policies/policies.component').then((m) => m.PoliciesComponent),
        title: 'Policies — Approval Gate',
      },
      {
        path: 'policies/:id',
        canActivate: [permissionGuard(P.POLICY_MANAGE)],
        loadComponent: () =>
          import('./features/policies/policy-edit.component').then((m) => m.PolicyEditComponent),
        title: 'Edit policy — Approval Gate',
      },
      {
        path: 'roles',
        canActivate: [permissionGuard(P.ROLE_MANAGE)],
        loadComponent: () =>
          import('./features/roles/roles.component').then((m) => m.RolesComponent),
        title: 'Roles — Approval Gate',
      },
      {
        path: 'roles/:id',
        canActivate: [permissionGuard(P.ROLE_MANAGE)],
        loadComponent: () =>
          import('./features/roles/role-detail.component').then((m) => m.RoleDetailComponent),
        title: 'Role — Approval Gate',
      },
      {
        path: 'groups',
        canActivate: [permissionGuard(P.GROUP_MANAGE)],
        loadComponent: () =>
          import('./features/groups/groups.component').then((m) => m.GroupsComponent),
        title: 'Groups — Approval Gate',
      },
      {
        path: 'groups/:id',
        canActivate: [permissionGuard(P.GROUP_MANAGE)],
        loadComponent: () =>
          import('./features/groups/group-detail.component').then((m) => m.GroupDetailComponent),
        title: 'Group — Approval Gate',
      },
      {
        path: 'users',
        canActivate: [permissionGuard(P.USER_MANAGE)],
        loadComponent: () =>
          import('./features/users/users.component').then((m) => m.UsersComponent),
        title: 'Users — Approval Gate',
      },
      {
        path: 'users/:id',
        canActivate: [permissionGuard(P.USER_MANAGE)],
        loadComponent: () =>
          import('./features/users/user-detail.component').then((m) => m.UserDetailComponent),
        title: 'User — Approval Gate',
      },
      {
        path: 'audit',
        canActivate: [permissionGuard(P.AUDIT_VIEW)],
        loadComponent: () =>
          import('./features/audit/audit.component').then((m) => m.AuditComponent),
        title: 'Audit — Approval Gate',
      },
      {
        path: 'translations',
        canActivate: [permissionGuard(P.I18N_MANAGE)],
        loadComponent: () =>
          import('./features/translations/translations.component').then((m) => m.TranslationsComponent),
        title: 'Translations — Approval Gate',
      },
      {
        path: 'settings',
        canActivate: [permissionGuard(P.SETTINGS_MANAGE)],
        loadComponent: () =>
          import('./features/settings/settings.component').then((m) => m.SettingsComponent),
        title: 'Settings — Approval Gate',
      },
      {
        path: 'backup',
        canActivate: [permissionGuard(P.SYSTEM_BACKUP)],
        loadComponent: () =>
          import('./features/backup/backup.component').then((m) => m.BackupComponent),
        title: 'Backup & restore — Approval Gate',
      },
      {
        path: 'freeze',
        canActivate: [permissionGuard(P.FREEZE_MANAGE)],
        loadComponent: () =>
          import('./features/freeze/freeze.component').then((m) => m.FreezeComponent),
        title: 'Change freezes — Approval Gate',
      },
      {
        path: 'policy-changes',
        canActivate: [permissionGuard(P.POLICY_MANAGE)],
        loadComponent: () =>
          import('./features/policies/policy-changes.component').then((m) => m.PolicyChangesComponent),
        title: 'Policy changes — Approval Gate',
      },
      {
        path: 'account',
        loadComponent: () =>
          import('./features/account/account.component').then((m) => m.AccountComponent),
        title: 'My account — Approval Gate',
      },
      {
        path: 'delegations',
        loadComponent: () =>
          import('./features/delegations/delegations.component').then((m) => m.DelegationsComponent),
        title: 'Delegations — Approval Gate',
      },
    ],
  },
  { path: '**', redirectTo: '' },
];
