import { provideHttpClient, withInterceptors } from '@angular/common/http';
import {
  ApplicationConfig, inject, provideAppInitializer, provideBrowserGlobalErrorListeners,
} from '@angular/core';
import { provideAnimationsAsync } from '@angular/platform-browser/animations/async';
import { provideRouter, withComponentInputBinding, withInMemoryScrolling } from '@angular/router';
import { routes } from './app.routes';
import { authInterceptor } from './core/auth.interceptor';
import { AuthService } from './core/auth.service';
import { I18nService } from './core/i18n.service';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    // Animations are loaded lazily, so they cost nothing on first paint.
    provideAnimationsAsync(),
    provideHttpClient(withInterceptors([authInterceptor])),
    provideRouter(
      routes,
      withComponentInputBinding(),
      withInMemoryScrolling({ scrollPositionRestoration: 'top', anchorScrolling: 'enabled' }),
    ),
    // Resolve config + any existing session BEFORE the first route renders, so
    // guards see a settled identity and the login screen never flashes for an
    // already-signed-in user.
    provideAppInitializer(() => {
      const auth = inject(AuthService);
      auth.loadConfig().subscribe({ error: () => undefined });
      // Load the interface strings from the DB before first paint so the UI is
      // localised immediately (public endpoint — works pre-login).
      inject(I18nService).init();
      return auth.bootstrap();
    }),
  ],
};
