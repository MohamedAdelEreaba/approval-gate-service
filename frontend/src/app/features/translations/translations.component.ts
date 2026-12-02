import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSelectModule } from '@angular/material/select';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { AdminApiService } from '../../core/admin-api.service';
import { AdminLocale, I18nEntry } from '../../core/models';
import { I18nService } from '../../core/i18n.service';
import { TranslatePipe } from '../../core/i18n.pipe';
import { ToastService } from '../../core/ui.service';

@Component({
  selector: 'ag-translations',
  imports: [
    CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatInputModule,
    MatProgressBarModule, MatSelectModule, MatSlideToggleModule, TranslatePipe,
  ],
  templateUrl: './translations.component.html',
  styleUrl: './translations.component.scss',
})
export class TranslationsComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);
  private i18n = inject(I18nService);

  readonly locales = signal<AdminLocale[]>([]);
  readonly active = signal<string>('ar');
  readonly entries = signal<I18nEntry[]>([]);
  readonly loading = signal(true);
  readonly savingKey = signal<string | null>(null);
  readonly query = signal('');
  readonly onlyMissing = signal(false);

  // new-language form
  adding = signal(false);
  newCode = '';
  newName = '';
  newDir: 'ltr' | 'rtl' = 'ltr';

  /** "Untranslated" = no value yet, or still identical to the English base. */
  private missing(e: I18nEntry): boolean {
    return !e.value || e.value === e.base;
  }

  readonly filtered = computed(() => {
    const q = this.query().trim().toLowerCase();
    const missingOnly = this.onlyMissing();
    return this.entries().filter((e) => {
      if (missingOnly && !this.missing(e)) return false;
      if (!q) return true;
      return e.key.toLowerCase().includes(q) || e.base.toLowerCase().includes(q)
        || (e.value || '').toLowerCase().includes(q);
    });
  });

  readonly activeLocale = computed(() =>
    this.locales().find((l) => l.code === this.active()) || null);

  ngOnInit(): void {
    this.admin.i18nLocales().subscribe({
      next: (r) => {
        this.locales.set(r.items);
        // Default to editing the first non-default (translatable) locale.
        const target = r.items.find((l) => !l.isDefault) || r.items[0];
        if (target) { this.active.set(target.code); this.loadCatalog(); }
        else this.loading.set(false);
      },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  pick(code: string): void { this.active.set(code); this.loadCatalog(); }

  private loadCatalog(): void {
    this.loading.set(true);
    this.admin.i18nCatalog(this.active()).subscribe({
      next: (c) => { this.entries.set(c.entries); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  save(e: I18nEntry): void {
    this.savingKey.set(e.key);
    this.admin.i18nSaveEntry(this.active(), e.key, e.value).subscribe({
      next: () => {
        this.savingKey.set(null);
        e.translated = true;
        // If we edited the language currently on screen, refresh it live.
        if (this.active() === this.i18n.lang()) this.i18n.load(this.active());
      },
      error: (err) => { this.savingKey.set(null); this.toast.error(this.toast.fromError(err)); },
    });
  }

  addLanguage(): void {
    const code = this.newCode.trim().toLowerCase();
    if (!code) return;
    this.admin.i18nAddLocale(code, this.newName.trim() || code, this.newDir).subscribe({
      next: (loc) => {
        this.toast.ok(`Added ${loc.name}.`);
        this.adding.set(false); this.newCode = ''; this.newName = '';
        this.locales.update((l) => [...l, { ...loc, strings: 0 }]);
        this.pick(loc.code);
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  toggleEnabled(loc: AdminLocale): void {
    this.admin.i18nPatchLocale(loc.code, { enabled: !loc.enabled }).subscribe({
      next: (updated) => this.locales.update((list) =>
        list.map((l) => (l.code === loc.code ? { ...l, enabled: updated.enabled } : l))),
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  // ---- bulk import / export -------------------------------------------------
  readonly importing = signal(false);

  /** A file picked from the hidden <input>. Upserts every non-empty cell. */
  onFile(input: HTMLInputElement): void {
    const file = input.files?.[0];
    input.value = '';                     // allow re-picking the same file
    if (!file) return;
    this.importing.set(true);
    this.admin.i18nImport(file).subscribe({
      next: (r) => {
        this.importing.set(false);
        let msg = `Imported: ${r.created} added, ${r.updated} updated (${r.locales.join(', ')}).`;
        if (r.unknownColumns.length) msg += ` Ignored columns: ${r.unknownColumns.join(', ')}.`;
        this.toast.ok(msg);
        this.loadCatalog();
        // Refresh the live UI if the language on screen was among those imported.
        if (r.locales.includes(this.i18n.lang())) this.i18n.load(this.i18n.lang());
      },
      error: (err) => { this.importing.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }
}
