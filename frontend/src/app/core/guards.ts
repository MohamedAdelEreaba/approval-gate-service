import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { AuthService } from './auth.service';
import { P } from './models';

/** Require a signed-in user; remember where they were headed. */
export const authGuard: CanActivateFn = (_route, state) => {
  const auth = inject(AuthService);
  const router = inject(Router);
  if (auth.isAuthenticated()) return true;
  return router.createUrlTree(['/login'], { queryParams: { returnUrl: state.url } });
};

/**
 * Gate a route on permissions, sending the unqualified to wherever they *can*
 * go. A user administrator has no queue, so bouncing everyone to `/queue` would
 * strand them on a page they aren't allowed to see.
 */
export function permissionGuard(...permissions: string[]): CanActivateFn {
  return (_route, state) => {
    const auth = inject(AuthService);
    const router = inject(Router);
    if (!auth.isAuthenticated()) {
      return router.createUrlTree(['/login'], { queryParams: { returnUrl: state.url } });
    }
    return auth.can(...permissions) ? true : router.createUrlTree([landingFor(auth)]);
  };
}

/**
 * The first route this user is actually allowed to open.
 *
 * Roles are deliberately narrow now — a policy administrator sees only Policies,
 * a user administrator only identity — so there is no single home page that
 * works for everyone.
 */
export function landingFor(auth: AuthService): string {
  if (auth.can(P.QUEUE_VIEW)) return '/queue';
  if (auth.can(P.POLICY_MANAGE)) return '/policies';
  if (auth.can(P.USER_MANAGE)) return '/users';
  if (auth.can(P.ROLE_MANAGE)) return '/roles';
  if (auth.can(P.GROUP_MANAGE)) return '/groups';
  if (auth.can(P.DASHBOARD_VIEW)) return '/dashboard';
  if (auth.can(P.AUDIT_VIEW)) return '/audit';
  return '/delegations';
}
