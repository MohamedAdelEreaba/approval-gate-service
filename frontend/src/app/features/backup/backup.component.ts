import { CommonModule } from '@angular/common';
import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCheckboxModule } from '@angular/material/checkbox';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { AdminApiService } from '../../core/admin-api.service';
import { ToastService } from '../../core/ui.service';

const SECTIONS: { key: string; label: string; note: string }[] = [
  { key: 'roles', label: 'Roles', note: 'permissions' },
  { key: 'groups', label: 'Groups', note: 'members’ roles' },
  { key: 'users', label: 'Users', note: 'profiles, roles, group membership' },
  { key: 'policies', label: 'Policies', note: 'stages, windows, SLA, auto-approve' },
  { key: 'settings', label: 'Settings', note: 'runtime configuration' },
  { key: 'translations', label: 'Translations', note: 'languages & strings' },
  { key: 'freezes', label: 'Change freezes', note: 'blackout windows' },
];

@Component({
  selector: 'ag-backup',
  imports: [CommonModule, FormsModule, MatButtonModule, MatCheckboxModule, MatSlideToggleModule],
  template: `
  <div class="ag-page">
    <div class="ag-page-head"><div>
      <h1>Backup &amp; restore</h1>
      <p>Export any part of the system to a single JSON file, and restore it here or on
        another environment. Every export and restore is audited.</p>
    </div></div>

    <div class="wrap">
      <!-- export -->
      <div class="ag-card block">
        <div class="group-head">Export a backup</div>
        <p class="ag-muted sub">Choose what to include, then download.</p>
        <div class="grid">
          @for (s of sections; track s.key) {
            <label class="pick">
              <mat-checkbox [ngModel]="exportSel().has(s.key)"
                            (ngModelChange)="toggle(exportSel, s.key)"></mat-checkbox>
              <span><b>{{ s.label }}</b><span class="ag-muted"> — {{ s.note }}</span></span>
            </label>
          }
        </div>
        <div class="foot">
          <mat-slide-toggle [(ngModel)]="includeSecrets"
                            matTooltip="Include SMTP/AD passwords (decrypted) in the file">
            Include secrets
          </mat-slide-toggle>
          @if (includeSecrets()) {
            <span class="ag-chip rejected">the file will contain credentials — store it securely</span>
          }
          <span class="ag-spacer"></span>
          <button mat-flat-button color="primary" [disabled]="exportSel().size === 0"
                  (click)="exportBackup()">
            <span class="material-symbols-outlined">download</span> Export ({{ exportSel().size }})
          </button>
        </div>
      </div>

      <!-- restore -->
      <div class="ag-card block">
        <div class="group-head">Restore from a backup</div>
        <p class="ag-muted sub">Upload a backup file, choose which sections to apply.</p>
        <button mat-stroked-button (click)="file.click()">
          <span class="material-symbols-outlined">upload</span> Choose backup file…
        </button>
        <input #file type="file" hidden accept=".json,application/json" (change)="onFile(file)" />

        @if (bundle(); as b) {
          <p class="loaded ag-muted">Loaded backup
            @if (b.exportedAt) { from {{ b.exportedAt }} } — select sections to restore:</p>
          <div class="grid">
            @for (s of presentSections(); track s.key) {
              <label class="pick">
                <mat-checkbox [ngModel]="restoreSel().has(s.key)"
                              (ngModelChange)="toggle(restoreSel, s.key)"></mat-checkbox>
                <span><b>{{ s.label }}</b></span>
              </label>
            }
          </div>
          <div class="foot">
            <mat-slide-toggle [(ngModel)]="replace"
                              matTooltip="Overwrite existing entries and prune to match the file">
              Replace (overwrite &amp; prune)
            </mat-slide-toggle>
            @if (!replace()) { <span class="ag-muted">Merge — only add / update</span> }
            <span class="ag-spacer"></span>
            <button mat-flat-button color="primary" [disabled]="restoreSel().size === 0 || restoring()"
                    (click)="restore()">
              <span class="material-symbols-outlined">restore</span> Restore ({{ restoreSel().size }})
            </button>
          </div>
        }

        @if (result(); as r) {
          <div class="result">
            <b>Restore complete.</b>
            <ul>
              @for (row of resultRows(r); track row.section) {
                <li>{{ row.section }}: {{ row.summary }}</li>
              }
            </ul>
          </div>
        }
      </div>
    </div>
  </div>
  `,
  styles: [`
    .wrap { max-width: 760px; }
    .block { margin-bottom: 18px; padding: 20px 24px; }
    .group-head { font-size: .72rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase; color: var(--ag-text-dim); }
    .sub { margin: 6px 0 16px; font-size: .85rem; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 8px 20px; }
    .pick { display: flex; align-items: center; gap: 6px; font-size: .9rem; }
    .foot { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--ag-border); }
    .loaded { margin: 16px 0 10px; font-size: .85rem; }
    .result { margin-top: 16px; padding: 12px 14px; border: 1px solid var(--ag-border); border-radius: 10px; background: var(--ag-surface-2); font-size: .88rem; }
    .result ul { margin: 8px 0 0; padding-left: 18px; }
  `],
})
export class BackupComponent {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);

  readonly sections = SECTIONS;
  readonly exportSel = signal<Set<string>>(new Set(SECTIONS.map((s) => s.key)));
  readonly includeSecrets = signal(false);
  readonly bundle = signal<{ exportedAt?: string; sections?: Record<string, unknown> } | null>(null);
  readonly restoreSel = signal<Set<string>>(new Set());
  readonly replace = signal(false);
  readonly restoring = signal(false);
  readonly result = signal<Record<string, Record<string, number>> | null>(null);

  toggle(sig: { (): Set<string>; set: (v: Set<string>) => void }, key: string): void {
    const next = new Set(sig());
    next.has(key) ? next.delete(key) : next.add(key);
    sig.set(next);
  }

  presentSections() {
    const present = this.bundle()?.sections || {};
    return this.sections.filter((s) => s.key in present);
  }

  exportBackup(): void {
    this.admin.backupExport([...this.exportSel()], this.includeSecrets()).subscribe({
      next: (data) => {
        const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        const stamp = new Date().toISOString().slice(0, 10);
        a.href = url; a.download = `approval-gate-backup-${stamp}.json`; a.click();
        URL.revokeObjectURL(url);
        this.toast.ok('Backup downloaded.');
      },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  onFile(input: HTMLInputElement): void {
    const f = input.files?.[0];
    input.value = '';
    if (!f) return;
    f.text().then((text) => {
      let parsed: { sections?: Record<string, unknown> };
      try { parsed = JSON.parse(text); }
      catch { this.toast.error('That file is not valid JSON.'); return; }
      if (!parsed.sections) { this.toast.error('That doesn’t look like a backup file.'); return; }
      this.bundle.set(parsed);
      this.restoreSel.set(new Set(Object.keys(parsed.sections)));
      this.result.set(null);
    });
  }

  restore(): void {
    const b = this.bundle();
    if (!b) return;
    if (this.replace() && !confirm('Replace mode overwrites existing entries and prunes '
      + 'anything not in the file. Continue?')) return;
    this.restoring.set(true);
    this.admin.backupImport(b, [...this.restoreSel()], this.replace()).subscribe({
      next: (r) => {
        this.restoring.set(false);
        this.result.set(r.restored);
        this.toast.ok('Restore complete.');
      },
      error: (err) => { this.restoring.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  resultRows(r: Record<string, Record<string, number>>) {
    return Object.entries(r).map(([section, counts]) => ({
      section,
      summary: Object.entries(counts).map(([k, v]) => `${v} ${k}`).join(', '),
    }));
  }
}
