import { Pipe, PipeTransform, inject } from '@angular/core';
import { I18nService } from './i18n.service';

/**
 * `{{ 'nav.queue' | t }}` — translate a key in the active language.
 * Impure so it re-renders when the language flips (the work is a dict lookup).
 * Pass params for interpolation: `{{ 'queue.selected' | t: { n: count } }}`.
 */
@Pipe({ name: 't', pure: false })
export class TranslatePipe implements PipeTransform {
  private i18n = inject(I18nService);
  transform(key: string, params?: Record<string, string | number>): string {
    return this.i18n.t(key, params);
  }
}
