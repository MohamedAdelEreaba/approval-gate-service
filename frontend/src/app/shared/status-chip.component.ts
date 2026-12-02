import { CommonModule } from '@angular/common';
import { Component, Input } from '@angular/core';
import { TranslatePipe } from '../core/i18n.pipe';

const ICONS: Record<string, string> = {
  pending: 'schedule', approved: 'check_circle', rejected: 'cancel',
  expired: 'timer_off', canceled: 'block',
};

@Component({
  selector: 'ag-status-chip',
  imports: [CommonModule, TranslatePipe],
  template: `
    <span class="ag-chip" [ngClass]="status">
      <span class="material-symbols-outlined">{{ icon }}</span>{{ 'status.' + status | t }}
    </span>
  `,
})
export class StatusChipComponent {
  @Input({ required: true }) status = 'pending';
  get icon(): string { return ICONS[this.status] ?? 'help'; }
}
