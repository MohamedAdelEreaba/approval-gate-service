import { Component, EventEmitter, Input, Output, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatTooltipModule } from '@angular/material/tooltip';
import { AdminApiService } from '../core/admin-api.service';
import { ToastService } from '../core/ui.service';
import { TranslatePipe } from '../core/i18n.pipe';

type Section = 'roles' | 'groups' | 'users';

/** Export / Import buttons for a bulk-manageable entity (roles, groups, users).
 *  Export downloads a JSON file; Import uploads one and upserts. */
@Component({
  selector: 'ag-bulk-buttons',
  imports: [MatButtonModule, MatTooltipModule, TranslatePipe],
  template: `
    <button mat-stroked-button (click)="doExport()" [matTooltip]="'Download all ' + section + ' as JSON'">
      <span class="material-symbols-outlined">download</span> {{ 'btn.export' | t }}
    </button>
    <button mat-stroked-button (click)="file.click()" [matTooltip]="'Import ' + section + ' from JSON'">
      <span class="material-symbols-outlined">upload</span> {{ 'btn.import' | t }}
    </button>
    <input #file type="file" hidden accept=".json,application/json" (change)="onFile(file)" />
  `,
})
export class BulkButtonsComponent {
  @Input({ required: true }) section!: Section;
  @Output() changed = new EventEmitter<void>();

  private admin = inject(AdminApiService);
  private toast = inject(ToastService);

  doExport(): void {
    this.admin.entityExport(this.section).subscribe({
      next: (data) => {
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url; a.download = `${this.section}.json`; a.click();
        URL.revokeObjectURL(url);
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  onFile(input: HTMLInputElement): void {
    const f = input.files?.[0];
    input.value = '';
    if (!f) return;
    f.text().then((text) => {
      let parsed: { items?: unknown[] } | unknown[];
      try { parsed = JSON.parse(text); }
      catch { this.toast.error('That file is not valid JSON.'); return; }
      const items = Array.isArray(parsed) ? parsed : (parsed.items || []);
      const replace = confirm(`Import ${this.section}. Update entries whose key/username `
        + 'already exists? OK = overwrite existing, Cancel = only add new ones.');
      this.admin.entityImport(this.section, items as unknown[], replace).subscribe({
        next: (r) => {
          this.toast.ok(`Imported ${this.section}: ${r.created} added, ${r.updated} updated, `
            + `${r.skipped} skipped.`);
          this.changed.emit();
        },
        error: (err) => this.toast.error(this.toast.fromError(err)),
      });
    });
  }
}
