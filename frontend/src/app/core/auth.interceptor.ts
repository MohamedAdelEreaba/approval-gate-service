import { HttpErrorResponse, HttpInterceptorFn } from '@angular/common/http';
import { inject } from '@angular/core';
import { Router } from '@angular/router';
import { throwError } from 'rxjs';
import { catchError } from 'rxjs/operators';
import { AuthService } from './auth.service';

/**
 * Every request is same-origin and must carry the session cookie, so
 * `withCredentials` is forced on. A 401 anywhere means the session lapsed —
 * drop the cached identity and bounce to sign-in (unless we're already there).
 */
export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const auth = inject(AuthService);
  const router = inject(Router);

  const withCreds = req.clone({ withCredentials: true });

  return next(withCreds).pipe(
    catchError((err: HttpErrorResponse) => {
      const isAuthProbe = req.url.endsWith('/api/me') || req.url.endsWith('/api/login');
      if (err.status === 401 && !isAuthProbe) {
        auth.me.set(null);
        const url = router.url;
        if (!url.startsWith('/login')) {
          // A 401 here means the session lapsed (idle timeout, absolute cap, or
          // an administrator revoking it) rather than a bad password.
          router.navigate(['/login'],
            { queryParams: { returnUrl: url, reason: 'expired' } });
        }
      }
      return throwError(() => err);
    }),
  );
};
