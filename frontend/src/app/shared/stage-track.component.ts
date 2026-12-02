import { CommonModule } from '@angular/common';
import { Component, Input } from '@angular/core';
import { Run } from '../core/models';

/** The row of pips that shows how far a build is through its gate. */
@Component({
  selector: 'ag-stage-track',
  imports: [CommonModule],
  template: `
    <div class="track">
      <div class="pips">
        @for (p of pips; track $index) {
          <span class="pip" [ngClass]="p"></span>
        }
      </div>
      <div class="track-label ag-muted">
        @if (run.status === 'pending' && run.currentStage) {
          Stage {{ run.stagesCleared + 1 }}/{{ run.stagesTotal }} · {{ run.currentStage }}
          @if (run.approvalsOutstanding > 0) {
            · {{ run.approvalsOutstanding }} more approval{{ run.approvalsOutstanding === 1 ? '' : 's' }}
          }
        } @else {
          {{ run.stagesCleared }}/{{ run.stagesTotal }} stages cleared
        }
      </div>
    </div>
  `,
  styles: [`
    .track { display: flex; flex-direction: column; gap: 7px; }
    .pips { display: flex; gap: 5px; }
    .pip { height: 6px; flex: 1; border-radius: 999px; background: var(--ag-border); }
    .pip.done { background: var(--ag-approved); }
    .pip.active { background: var(--ag-primary); animation: pulse 1.6s ease-in-out infinite; }
    .pip.rejected { background: var(--ag-rejected); }
    .track-label { font-size: .78rem; }
    @keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: .45; } }
  `],
})
export class StageTrackComponent {
  @Input({ required: true }) run!: Run;

  get pips(): string[] {
    const total = this.run.stagesTotal || 0;
    const cleared = this.run.stagesCleared || 0;
    const out: string[] = [];
    for (let i = 0; i < total; i++) {
      if (i < cleared) out.push('done');
      else if (i === cleared && this.run.status === 'pending') out.push('active');
      else if (this.run.status === 'rejected' && i === cleared) out.push('rejected');
      else out.push('');
    }
    return out;
  }
}
