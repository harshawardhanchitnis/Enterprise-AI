import { ChangeDetectionStrategy, Component } from '@angular/core';
import { MapView } from '../../shared/map-view';

@Component({
  selector: 'eai-map-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [MapView],
  template: `
    <div class="page wide">
      <div class="page-head">
        <div>
          <span class="eyebrow">Dependency graph</span>
          <h1>What breaks if something changes</h1>
          <p>Find a column, table, class, endpoint, measure or ETL step, then walk the graph across code, the database,
            ETL packages and Power BI. Every box and line comes from parsed sources; nothing here is drawn by a model.</p>
        </div>
      </div>
      <eai-map-view />
    </div>
  `,
  styles: ['.wide { max-width: 1480px; }'],
})
export class MapPage {}
