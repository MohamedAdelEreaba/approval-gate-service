import { BreakpointObserver, Breakpoints } from '@angular/cdk/layout';
import { CommonModule } from '@angular/common';
import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { MatBadgeModule } from '@angular/material/badge';
import { MatButtonModule } from '@angular/material/button';
import { MatDividerModule } from '@angular/material/divider';
import { MatListModule } from '@angular/material/list';
import { MatMenuModule } from '@angular/material/menu';
import { MatSidenav, MatSidenavModule } from '@angular/material/sidenav';
import { MatToolbarModule } from '@angular/material/toolbar';
import { MatTooltipModule } from '@angular/material/tooltip';
import { NavigationEnd, Router, RouterModule } from '@angular/router';
import { Subscription, filter } from 'rxjs';
import { AuthService } from '../core/auth.service';
import { NotifyService } from '../core/notify.service';
import { P } from '../core/models';
import { ThemeService, ToastService } from '../core/ui.service';
import { I18nService } from '../core/i18n.service';
import { TranslatePipe } from '../core/i18n.pipe';

interface NavItem { label: string; icon: string; link: string; show: () => boolean; }

@Component({
  selector: 'ag-shell',
  imports: [
    CommonModule, RouterModule, MatSidenavModule, MatToolbarModule, MatListModule,
    MatButtonModule, MatMenuModule, MatBadgeModule, MatTooltipModule, MatDividerModule,
    TranslatePipe,
  ],
  templateUrl: './shell.component.html',
  styleUrl: './shell.component.scss',
})
export class ShellComponent implements OnInit, OnDestroy {
  auth = inject(AuthService);
  theme = inject(ThemeService);
  i18n = inject(I18nService);
  notify = inject(NotifyService);
  private router = inject(Router);
  private toast = inject(ToastService);
  private bp = inject(BreakpointObserver);

  readonly handset = signal(false);
  /** A translation key, resolved in the template, so the title flips with language. */
  readonly pageTitle = signal('nav.queue');
  private subs = new Subscription();

  private readonly labels: Record<string, string> = {
    queue: 'nav.queue', dashboard: 'nav.dashboard', runs: 'nav.buildDetail',
    policies: 'nav.policies', roles: 'nav.roles', groups: 'nav.groups',
    users: 'nav.users', audit: 'nav.audit', delegations: 'nav.delegations',
    analytics: 'nav.analytics', tokens: 'nav.tokens', translations: 'nav.translations',
    settings: 'nav.settings', freeze: 'nav.freeze', 'policy-changes': 'nav.policyChanges',
    account: 'nav.account', backup: 'nav.backup',
  };

  /**
   * Every entry is gated on a permission, so the nav shows exactly what this
   * person can reach — a user administrator gets Users/Groups/Roles and no
   * queue, a policy administrator gets Policies and nothing else.
   */
  readonly nav: NavItem[] = [
    { label: 'nav.queue', icon: 'inbox', link: '/queue',
      show: () => this.auth.can(P.QUEUE_VIEW) },
    { label: 'nav.dashboard', icon: 'monitoring', link: '/dashboard',
      show: () => this.auth.can(P.DASHBOARD_VIEW) },
    { label: 'nav.analytics', icon: 'insights', link: '/analytics',
      show: () => this.auth.can(P.DASHBOARD_VIEW) },
    { label: 'nav.policies', icon: 'rule', link: '/policies',
      show: () => this.auth.can(P.POLICY_MANAGE) },
    { label: 'nav.users', icon: 'manage_accounts', link: '/users',
      show: () => this.auth.can(P.USER_MANAGE) },
    { label: 'nav.groups', icon: 'groups', link: '/groups',
      show: () => this.auth.can(P.GROUP_MANAGE) },
    { label: 'nav.roles', icon: 'shield_person', link: '/roles',
      show: () => this.auth.can(P.ROLE_MANAGE) },
    { label: 'nav.policyChanges', icon: 'fact_check', link: '/policy-changes',
      show: () => this.auth.can(P.POLICY_MANAGE) },
    { label: 'nav.freeze', icon: 'ac_unit', link: '/freeze',
      show: () => this.auth.can(P.FREEZE_MANAGE) },
    { label: 'nav.audit', icon: 'history', link: '/audit',
      show: () => this.auth.can(P.AUDIT_VIEW) },
    { label: 'nav.translations', icon: 'translate', link: '/translations',
      show: () => this.auth.can(P.I18N_MANAGE) },
    { label: 'nav.settings', icon: 'settings', link: '/settings',
      show: () => this.auth.can(P.SETTINGS_MANAGE) },
    { label: 'nav.backup', icon: 'cloud_sync', link: '/backup',
      show: () => this.auth.can(P.SYSTEM_BACKUP) },
    { label: 'nav.delegations', icon: 'swap_horiz', link: '/delegations',
      show: () => this.auth.can(P.DELEGATION_USE) },
  ];

  readonly visibleNav = computed(() => this.nav.filter((n) => n.show()));
  readonly initials = computed(() => {
    const name = this.auth.me()?.displayName || this.auth.me()?.username || '?';
    return name.split(/\s+/).slice(0, 2).map((p) => p[0]?.toUpperCase() ?? '').join('') || '?';
  });
  readonly roleLabel = computed(() => {
    const roles = this.auth.me()?.roles ?? [];
    return roles.length ? roles.join(' · ') : 'no role';
  });
  /** The bell only makes sense to someone who can open a build. */
  readonly showBell = computed(() => this.auth.can(P.QUEUE_VIEW));

  ngOnInit(): void {
    // Only poll for new builds if this person is allowed to see any.
    if (this.showBell()) this.notify.start();
    this.subs.add(
      this.bp.observe([Breakpoints.Handset, Breakpoints.Small])
        .subscribe((s) => this.handset.set(s.matches)),
    );
    // Seed from the URL we are already on: the first NavigationEnd fires before
    // this component exists, so subscribing alone leaves the title stale.
    this.setTitleFrom(this.router.url);
    this.subs.add(
      this.router.events.pipe(filter((e) => e instanceof NavigationEnd))
        .subscribe((e) => this.setTitleFrom((e as NavigationEnd).urlAfterRedirects)),
    );
  }

  ngOnDestroy(): void {
    this.subs.unsubscribe();
    this.notify.stop();
  }

  private setTitleFrom(url: string): void {
    const seg = url.split('?')[0].split('/')[1] || 'queue';
    this.pageTitle.set(this.labels[seg] ?? 'nav.queue');
  }

  closeIfHandset(nav: MatSidenav): void {
    if (this.handset()) nav.close();
  }

  onBellOpened(): void {
    this.notify.markSeen();
  }

  signOut(): void {
    this.auth.logout().subscribe({
      next: () => { this.notify.stop(); this.router.navigate(['/login']); },
      error: () => { this.router.navigate(['/login']); },
    });
  }

  fullLogout(): void {
    // Also ends the server session + any Keycloak SSO session.
    this.notify.stop();
    window.location.href = '/logout';
  }
}
