import { CommonModule } from '@angular/common';
import { Component, EventEmitter, Input, Output, signal } from '@angular/core';
import { TranslatePipe } from '../core/i18n.pipe';

export type BoardView = 'grid' | 'list';

/**
 * Grid/list switch for a board, remembered per board so someone who prefers
 * dense tables keeps them across visits.
 */
@Component({
  selector: 'ag-view-toggle',
  imports: [CommonModule],
  template: `
    <div class="switch" role="group" aria-label="Layout">
      <button type="button" [class.on]="view() === 'grid'" (click)="pick('grid')"
              aria-label="Grid view" title="Grid">
        <span class="material-symbols-outlined">grid_view</span>
      </button>
      <button type="button" [class.on]="view() === 'list'" (click)="pick('list')"
              aria-label="List view" title="List">
        <span class="material-symbols-outlined">view_list</span>
      </button>
    </div>
  `,
  styles: [`
    .switch {
      display: inline-flex; gap: 2px; padding: 3px;
      border: 1px solid var(--ag-border); border-radius: 11px;
      background: var(--ag-surface-2);
    }
    button {
      display: grid; place-items: center;
      width: 34px; height: 30px; border: 0; border-radius: 8px;
      background: transparent; color: var(--ag-text-dim); cursor: pointer;
    }
    button:hover { color: var(--ag-text); }
    button.on { background: var(--ag-surface); color: var(--ag-primary); box-shadow: var(--ag-shadow); }
    .material-symbols-outlined { font-size: 19px; }
  `],
})
export class ViewToggleComponent {
  /** Storage key, so each board remembers its own layout. */
  @Input({ required: true }) board = '';
  @Output() viewChange = new EventEmitter<BoardView>();

  readonly view = signal<BoardView>('grid');
  private initialised = false;

  ngOnInit(): void {
    let saved: string | null = null;
    try { saved = localStorage.getItem(this.key()); } catch { /* ignore */ }
    const v: BoardView = saved === 'list' ? 'list' : 'grid';
    this.view.set(v);
    this.initialised = true;
    this.viewChange.emit(v);
  }

  pick(v: BoardView): void {
    if (this.view() === v) return;
    this.view.set(v);
    try { localStorage.setItem(this.key(), v); } catch { /* ignore */ }
    if (this.initialised) this.viewChange.emit(v);
  }

  private key(): string { return `ag-view-${this.board}`; }
}


/** Page numbers with a compact window, plus a page-size chooser. */
@Component({
  selector: 'ag-paginator',
  imports: [CommonModule, TranslatePipe],
  template: `
    @if (total > 0) {
      <nav class="pager" aria-label="Pagination">
        <span class="range ag-muted">
          {{ first }}–{{ last }} of {{ total }}
        </span>

        <div class="spacer"></div>

        @if (pages > 1) {
          <button class="pg" [disabled]="page <= 1" (click)="go(page - 1)" aria-label="Previous page">
            <span class="material-symbols-outlined">chevron_left</span>
          </button>

          @for (p of window(); track $index) {
            @if (p === null) {
              <span class="gap">…</span>
            } @else {
              <button class="pg num" [class.current]="p === page" (click)="go(p)"
                      [attr.aria-current]="p === page ? 'page' : null">{{ p }}</button>
            }
          }

          <button class="pg" [disabled]="page >= pages" (click)="go(page + 1)" aria-label="Next page">
            <span class="material-symbols-outlined">chevron_right</span>
          </button>
        }

        <label class="size">
          <span class="ag-muted">{{ 'pg.perPage' | t }}</span>
          <select (change)="resize($event)">
            @for (n of sizes; track n) {
              <option [value]="n" [selected]="n === pageSize">{{ n }}</option>
            }
          </select>
        </label>
      </nav>
    }
  `,
  styles: [`
    .pager {
      display: flex; align-items: center; gap: 6px; flex-wrap: wrap;
      margin-top: 18px; padding-top: 14px; border-top: 1px solid var(--ag-border);
    }
    .spacer { flex: 1 1 auto; }
    .range { font-size: .82rem; }
    .pg {
      min-width: 34px; height: 34px; border-radius: 9px; cursor: pointer;
      border: 1px solid var(--ag-border); background: var(--ag-surface);
      color: var(--ag-text); font-weight: 600; font-size: .85rem;
      display: inline-grid; place-items: center;
    }
    .pg:hover:not(:disabled):not(.current) { border-color: var(--ag-primary); color: var(--ag-primary); }
    .pg:disabled { opacity: .4; cursor: default; }
    .pg.current { background: var(--ag-primary); color: #fff; border-color: var(--ag-primary); }
    .gap { padding: 0 4px; color: var(--ag-text-dim); }
    .material-symbols-outlined { font-size: 19px; }
    .size { display: inline-flex; align-items: center; gap: 6px; font-size: .82rem; margin-left: 8px; }
    .size select {
      border: 1px solid var(--ag-border); background: var(--ag-surface);
      color: var(--ag-text); border-radius: 8px; padding: 5px 8px; font: inherit;
    }
  `],
})
export class PaginatorComponent {
  @Input() page = 1;
  @Input() pages = 1;
  @Input() total = 0;
  @Input() pageSize = 25;
  @Input() sizes = [10, 25, 50, 100];

  @Output() pageChange = new EventEmitter<number>();
  @Output() pageSizeChange = new EventEmitter<number>();

  get first(): number { return this.total ? (this.page - 1) * this.pageSize + 1 : 0; }
  get last(): number { return Math.min(this.page * this.pageSize, this.total); }

  go(p: number): void {
    if (p >= 1 && p <= this.pages && p !== this.page) this.pageChange.emit(p);
  }

  resize(e: Event): void {
    this.pageSizeChange.emit(Number((e.target as HTMLSelectElement).value));
  }

  /** [1, null, 4, 5, 6, null, 20] — `null` renders as an ellipsis. */
  window(): (number | null)[] {
    if (this.pages <= 7) {
      return Array.from({ length: this.pages }, (_, i) => i + 1);
    }
    const wanted = new Set<number>([1, this.pages]);
    for (let p = this.page - 1; p <= this.page + 1; p++) {
      if (p >= 1 && p <= this.pages) wanted.add(p);
    }
    const out: (number | null)[] = [];
    let prev = 0;
    for (const p of [...wanted].sort((a, b) => a - b)) {
      if (prev && p - prev > 1) out.push(null);
      out.push(p);
      prev = p;
    }
    return out;
  }
}
