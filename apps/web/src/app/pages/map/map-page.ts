import { ChangeDetectionStrategy, Component, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { type ColumnImpact, checkColumnImpact, fetchPassage } from '../../core/api';
import { MapView } from '../../shared/map-view';

@Component({
  selector: 'eai-map-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, MapView],
  template: `
    <div class="page wide">
      <div class="page-head">
        <div>
          <span class="eyebrow">Dependency graph</span>
          <h1>What breaks if something changes</h1>
          <p>Find a column, table, class, endpoint, measure or ETL step, then walk the graph across code, the database,
            ETL packages and Power BI.</p>
        </div>
      </div>
      <details class="change">
        <summary>Review a proposed column change</summary>
        <form (ngSubmit)="inspect()">
          <label for="column-change">Qualified column name or SQL diff</label>
          <textarea id="column-change" name="proposal" [(ngModel)]="proposal" maxlength="16000" rows="4"
            placeholder="sales.orders.customer_id"></textarea>
          <button type="submit" [disabled]="busy() || !proposal.trim()">{{ busy() ? 'Checking…' : 'Check impact' }}</button>
        </form>
        @if (error()) { <p role="alert">{{ error() }}</p> }
        @if (review(); as result) {
          @for (message of result.messages; track $index) { <p>{{ message }}</p> }
          @for (change of result.changes; track change.column) {
            <h2>{{ change.column }}</h2>
            @if (change.items.length === 0) { <p>No indexed dependents.</p> }
            @else {
              <table>
                <thead><tr><th>Dependent</th><th>Confidence</th><th>Source</th></tr></thead>
                <tbody>
                @for (item of change.items; track $index) {
                  <tr>
                    <td>{{ item.name }}</td><td>{{ item.confidence === 'verified' ? 'Confirmed' : 'Possible' }}</td>
                    <td>
                      @if (item.evidence; as evidence) {
                        <button type="button" (click)="openEvidence(evidence)">
                          {{ item.file ?? 'Evidence' }}{{ item.line ? ':' + item.line : '' }}
                        </button>
                      } @else { {{ item.file ?? 'Unavailable' }} }
                    </td>
                  </tr>
                }
                </tbody>
              </table>
            }
          }
        }
        @if (excerpt(); as text) { <pre aria-label="Source evidence">{{ text }}</pre> }
      </details>
      <eai-map-view />
    </div>
  `,
  styles: [`
    .wide { max-width: 1480px; }
    .change { margin-bottom: 1.5rem; border: 1px solid var(--line, #ccd2dc); border-radius: .65rem; padding: 1rem; }
    summary { cursor: pointer; font-weight: 600; }
    form { display: grid; gap: .6rem; margin-block: 1rem; }
    form button { justify-self: start; }
    textarea { font: inherit; padding: .6rem; }
    th, td { padding: .4rem .8rem .4rem 0; text-align: left; }
    pre { max-height: 20rem; overflow: auto; white-space: pre-wrap; }
  `],
})
export class MapPage {
  protected proposal = '';
  protected readonly busy = signal(false);
  protected readonly review = signal<ColumnImpact | null>(null);
  protected readonly error = signal('');
  protected readonly excerpt = signal('');

  protected async inspect(): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    this.review.set(null);
    this.excerpt.set('');
    try {
      this.review.set(await checkColumnImpact(this.proposal));
    } catch (error) {
      this.error.set(String(error));
    } finally {
      this.busy.set(false);
    }
  }

  protected async openEvidence(id: string): Promise<void> {
    this.error.set('');
    try {
      this.excerpt.set((await fetchPassage(id)).text);
    } catch (error) {
      this.error.set(String(error));
    }
  }
}
