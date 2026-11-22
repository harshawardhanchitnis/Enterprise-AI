import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { Router } from '@angular/router';
import { SessionService } from '../../core/session.service';
import { DataView } from '../../shared/data-view';

@Component({
  selector: 'eai-data-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DataView],
  template: `
    <div class="page">
      <div class="page-head">
        <div>
          <span class="eyebrow">Verified data answers</span>
          <h1>Numbers you can trace to a query</h1>
          <p>A question becomes one read-only SELECT, checked before it runs, and every number in the answer is traced to
            its result by code. Defined business metrics run their versioned definition.</p>
        </div>
      </div>
      <eai-data-view [sandboxes]="session.sandboxes()" [examples]="examples" [showQuality]="true" (trace)="trace($event)" />
    </div>
  `,
})
export class DataPage {
  protected readonly session = inject(SessionService);
  private readonly router = inject(Router);
  protected readonly examples = [
    'What is net revenue?',
    'How many customers does Wide World Importers have?',
    'Which Wide World Importers salesperson took the most orders in 2015, and how many?',
    'How many pets does each owner who lives in Madison have?',
  ];

  protected trace(id: string): void {
    void this.router.navigate(['/lineage'], { queryParams: { target: id } });
  }
}
