import { Component, inject } from '@angular/core';
import { Dir } from '@angular/cdk/bidi';
import { RouterOutlet } from '@angular/router';
import { I18nService } from './core/i18n.service';

@Component({
  selector: 'ag-root',
  imports: [RouterOutlet, Dir],
  // The [dir] directive feeds the CDK BiDi system, so every Material overlay
  // (menus, selects, snackbars) mirrors with the language. The service also sets
  // dir/lang on <html> for CSS and native controls.
  template: '<div [dir]="i18n.dir()"><router-outlet /></div>',
})
export class AppComponent {
  i18n = inject(I18nService);
}
