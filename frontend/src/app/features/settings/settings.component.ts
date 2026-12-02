import { CommonModule } from '@angular/common';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatProgressBarModule } from '@angular/material/progress-bar';
import { MatSlideToggleModule } from '@angular/material/slide-toggle';
import { MatTooltipModule } from '@angular/material/tooltip';
import { forkJoin } from 'rxjs';
import { AdminApiService } from '../../core/admin-api.service';
import { IntegrationsInfo, SettingItem } from '../../core/models';
import { ToastService } from '../../core/ui.service';

@Component({
  selector: 'ag-settings',
  imports: [
    CommonModule, FormsModule, MatButtonModule, MatFormFieldModule, MatInputModule,
    MatProgressBarModule, MatSlideToggleModule, MatTooltipModule,
  ],
  template: `
  <div class="ag-page">
    <div class="ag-page-head">
      <div>
        <h1>Settings</h1>
        <p>Runtime configuration, no redeploy. Every change is audited.
          @if (autosave()) { Autosave is on — changes save instantly. }
          @else { Autosave is off — review, then <b>Save</b>. }
        </p>
      </div>
      <div class="head-actions">
        <mat-slide-toggle [ngModel]="autosave()" (ngModelChange)="setAutosave($event)"
                          matTooltip="Save each change instantly, or stage them and Save manually">
          Autosave
        </mat-slide-toggle>
        @if (!autosave()) {
          @if (pendingCount() > 0) {
            <button mat-button (click)="discard()">Discard</button>
          }
          <button mat-flat-button color="primary" [disabled]="pendingCount() === 0 || saving()"
                  (click)="saveAll()">
            <span class="material-symbols-outlined">save</span>
            Save@if (pendingCount() > 0) { <span>&nbsp;({{ pendingCount() }})</span> }
          </button>
        }
      </div>
    </div>

    @if (loading()) { <mat-progress-bar mode="indeterminate"></mat-progress-bar> }

    <div class="wrap">
    @for (g of groups(); track g.name) {
      <div class="ag-card block">
        <div class="group-head">{{ g.name }}</div>
        @for (s of g.items; track s.key) {
          <div class="setting-row" [class.dirty]="pending().has(s.key)">
            <div class="s-info">
              <b>{{ s.label }}
                @if (pending().has(s.key)) { <span class="ag-chip pending">unsaved</span> }
              </b>
              <p class="ag-muted">{{ s.description }}</p>
            </div>
            <div class="s-control">
              @if (s.type === 'bool') {
                <mat-slide-toggle [ngModel]="s.value" (ngModelChange)="setBool(s, $event)"></mat-slide-toggle>
              } @else if (s.type === 'secret') {
                <mat-form-field appearance="outline" class="txt" subscriptSizing="dynamic">
                  <input matInput type="password" autocomplete="new-password"
                         [placeholder]="s.secretSet ? '•••••••• (set)' : 'not set'"
                         #sec (keyup.enter)="saveSecret(s, sec)" (blur)="saveSecret(s, sec)" />
                </mat-form-field>
              } @else {
                <mat-form-field appearance="outline"
                                [class.num]="s.type === 'int'" [class.txt]="s.type === 'string'"
                                subscriptSizing="dynamic">
                  <input matInput [type]="s.type === 'int' ? 'number' : 'text'"
                         [ngModel]="s.value" (change)="setValue(s, $any($event.target).value)" />
                </mat-form-field>
              }
            </div>
          </div>
        }
      </div>
    }

    @if (info(); as i) {
      <div class="ag-card block">
        <div class="group-head">OIDC / Keycloak
          <span class="eyebrow ag-muted">environment-driven — changing auth at runtime is unsafe</span>
        </div>
        <div class="integ">
          <div class="integ-head"><span class="material-symbols-outlined">key</span>
            <b>Single sign-on</b>
            <span class="ag-chip" [class.approved]="i.oidc.configured"
                  [class.expired]="!i.oidc.configured">{{ i.oidc.mode }}</span>
          </div>
          <dl>
            <dt>Issuer</dt><dd class="ag-mono">{{ i.oidc.issuer || '—' }}</dd>
            <dt>Client</dt><dd>{{ i.oidc.clientId || '—' }}</dd>
            <dt>Client secret</dt><dd>{{ i.oidc.clientSecretSet ? 'set' : 'not set' }}</dd>
          </dl>
          <p class="ag-muted note">{{ i.oidc.note }}</p>
        </div>
      </div>
    }
    </div>
  </div>
  `,
  styles: [`
    .wrap { max-width: 860px; }
    .head-actions { display: inline-flex; align-items: center; gap: 12px; }
    .block { margin-bottom: 16px; padding: 6px 20px 10px; }
    .setting-row.dirty { box-shadow: inset 3px 0 0 var(--ag-primary); padding-left: 10px; margin-left: -10px; }
    .group-head {
      display: flex; align-items: baseline; gap: 10px;
      font-size: .72rem; font-weight: 700; letter-spacing: .08em; text-transform: uppercase;
      color: var(--ag-text-dim); padding: 14px 0 6px;
    }
    .group-head .eyebrow { letter-spacing: 0; text-transform: none; font-weight: 500; font-size: .78rem; }
    .setting-row { display: flex; align-items: center; justify-content: space-between; gap: 24px; padding: 15px 0; border-top: 1px solid var(--ag-border); }
    .s-info { min-width: 0; }
    .s-info b { font-size: .9rem; }
    .s-info p { margin: 3px 0 0; font-size: .83rem; }
    .s-control { flex: 0 0 auto; display: flex; align-items: center; }
    .s-control .num { width: 96px; }
    .s-control .txt { width: 240px; }
    .integ-grid { display: grid; gap: 14px; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); padding-bottom: 8px; }
    .integ { border: 1px solid var(--ag-border); border-radius: 12px; padding: 14px; background: var(--ag-surface-2); }
    .integ-head { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
    .integ-head b { flex: 1; font-size: .9rem; }
    .integ dl { display: grid; grid-template-columns: auto 1fr; gap: 4px 12px; margin: 0; font-size: .82rem; }
    .integ dt { color: var(--ag-text-dim); }
    .integ dd { margin: 0; overflow-wrap: anywhere; }
    .note { font-size: .8rem; margin-top: 10px; }
  `],
})
export class SettingsComponent implements OnInit {
  private admin = inject(AdminApiService);
  private toast = inject(ToastService);

  private static readonly AUTOSAVE_KEY = 'ag-settings-autosave';

  readonly items = signal<SettingItem[]>([]);
  readonly info = signal<IntegrationsInfo | null>(null);
  readonly loading = signal(true);
  readonly saving = signal(false);
  readonly autosave = signal<boolean>(this.loadAutosave());
  /** Staged changes when autosave is off: key → the new value to persist. */
  readonly pending = signal<Map<string, boolean | number | string>>(new Map());
  readonly pendingCount = computed(() => this.pending().size);

  readonly groups = computed(() => {
    const by = new Map<string, SettingItem[]>();
    for (const s of this.items()) {
      if (!by.has(s.group)) by.set(s.group, []);
      by.get(s.group)!.push(s);
    }
    return [...by.entries()].map(([name, items]) => ({ name, items }));
  });

  ngOnInit(): void {
    this.reload();
    this.admin.integrations().subscribe({ next: (i) => this.info.set(i), error: () => undefined });
  }

  private reload(): void {
    this.loading.set(true);
    this.admin.settings().subscribe({
      next: (r) => { this.items.set(r.items); this.loading.set(false); },
      error: (err) => { this.loading.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  // ---- autosave toggle ------------------------------------------------------
  private loadAutosave(): boolean {
    try { return localStorage.getItem(SettingsComponent.AUTOSAVE_KEY) !== 'off'; }
    catch { return true; }
  }
  setAutosave(on: boolean): void {
    this.autosave.set(on);
    try { localStorage.setItem(SettingsComponent.AUTOSAVE_KEY, on ? 'on' : 'off'); } catch { /* */ }
    if (on && this.pending().size) this.saveAll();   // flush anything already staged
  }

  // ---- editing --------------------------------------------------------------
  setBool(s: SettingItem, value: boolean): void { s.value = value; this.stageOrSave(s, value); }
  setValue(s: SettingItem, raw: string): void {
    const v = s.type === 'int' ? Number(raw) : raw;
    s.value = v as never;
    this.stageOrSave(s, v);
  }

  /** Secrets: only a non-empty value counts; a blank field keeps the stored one. */
  saveSecret(s: SettingItem, input: HTMLInputElement): void {
    const val = input.value;
    if (!val) return;
    if (this.autosave()) {
      this.saveOne(s.key, val, () => { s.secretSet = true; input.value = ''; });
    } else {
      this.stage(s.key, val);
    }
  }

  private stageOrSave(s: SettingItem, value: boolean | number | string): void {
    if (this.autosave()) this.saveOne(s.key, value);
    else this.stage(s.key, value);
  }

  private stage(key: string, value: boolean | number | string): void {
    const m = new Map(this.pending());
    m.set(key, value);
    this.pending.set(m);
  }

  private saveOne(key: string, value: boolean | number | string, done?: () => void): void {
    this.admin.setSetting(key, value).subscribe({
      next: () => { done?.(); this.toast.ok('Saved.'); },
      error: (err) => this.toast.error(this.toast.fromError(err)),
    });
  }

  // ---- manual save ----------------------------------------------------------
  saveAll(): void {
    const entries = [...this.pending().entries()];
    if (!entries.length) return;
    this.saving.set(true);
    forkJoin(entries.map(([k, v]) => this.admin.setSetting(k, v))).subscribe({
      next: () => {
        this.saving.set(false);
        this.pending.set(new Map());
        this.toast.ok(`Saved ${entries.length} change${entries.length === 1 ? '' : 's'}.`);
        this.reload();                                // refresh secretSet + values
      },
      error: (err) => { this.saving.set(false); this.toast.error(this.toast.fromError(err)); },
    });
  }

  discard(): void {
    this.pending.set(new Map());
    this.reload();                                    // revert on-screen edits
  }
}
