import { ChangeDetectionStrategy, Component, inject, input } from '@angular/core';
import { SessionService } from '../../core/session.service';
import { LineageView } from '../../shared/lineage-view';

@Component({
  selector: 'eai-lineage-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [LineageView],
  template: `
    <div class="page wide">
      <div class="page-head">
        <div>
          <span class="eyebrow">Estate lineage</span>
          <h1>Sources, schedules and the reports they feed</h1>
          <p>The whole estate grouped by system or Power BI workspace. Open any asset to trace where its data comes
            from and which reports it reaches, with the source text behind every link.</p>
        </div>
      </div>
      <eai-lineage-view [systems]="session.systems()" [initialId]="target() ?? ''" [initialSystem]="system() ?? ''" />
    </div>
  `,
  styles: ['.wide { max-width: 1480px; }'],
})
export class LineagePage {
  protected readonly session = inject(SessionService);
  /** ?target=<graph id>: open a focused trace (the Data page's quality checks link here). */
  readonly target = input<string>();
  /** ?system=<name>: open the estate overview on that system (a chat diagram with no single asset links here). */
  readonly system = input<string>();
}
