import { ChangeDetectionStrategy, Component, computed, effect, inject, signal, untracked } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { type Diagram, fetchFlow } from '../../core/api';
import { SessionService } from '../../core/session.service';
import { FlowDiagram } from '../../shared/flow-diagram';

/** One system's whole data flow, interactive: sources, loads, warehouse, views, Power BI models and reports. */
@Component({
  selector: 'eai-flow-page',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, FlowDiagram],
  template: `
    <div class="page wide">
      <div class="head">
        <div>
          <span class="eyebrow">Data flow</span>
          <h1>How data moves through {{ system() || 'a system' }}</h1>
          <p>From source tables through their load statements, the warehouse, reporting views and Power BI models to
            the reports. Every arrow is an indexed dependency or a parsed load statement. Drag boxes to rearrange them;
            click one to trace it in Estate lineage.</p>
        </div>
        <div class="controls">
          <label class="field">System
            <select aria-label="System" [ngModel]="system()" (ngModelChange)="system.set($event)">
              @for (s of session.systems(); track s) { <option [value]="s">{{ s }}</option> }
            </select>
          </label>
          <label class="check"><input type="checkbox" [checked]="sources()" (change)="sources.set($any($event.target).checked)" />
            Show source tables</label>
        </div>
      </div>
      @if (error()) { <p class="note error">{{ error() }}</p> }
      @if (busy()) { <p class="hint"><span class="spin"></span> Drawing the flow…</p> }
      @if (flow(); as f) {
        @if (f.nodes.length) {
          <p class="hint">{{ f.nodes.length }} objects and {{ f.edges.length }} links@if (truncated()) {, the {{ f.nodes.length }} most connected of {{ total() }}}.</p>
          <eai-flow-diagram [diagram]="f" [title]="system() + ' data flow'" maxHeight="calc(100vh - 260px)" [autoFit]="true" />
        } @else {
          <p class="note">No load, view or report dependencies are indexed for {{ system() }}.</p>
        }
      }
    </div>
  `,
  styles: [`
    .page { padding: 22px 28px; }
    .head { display: flex; gap: 24px; align-items: flex-end; justify-content: space-between; flex-wrap: wrap; margin-bottom: 10px; }
    .head p { max-width: 760px; color: var(--muted); margin: 6px 0 0; }
    .controls { display: flex; align-items: flex-end; gap: 14px; }
    .controls .field { min-width: 200px; }
  `],
})
export class FlowPage {
  protected readonly session = inject(SessionService);
  protected readonly system = signal('');
  protected readonly sources = signal(true);
  protected readonly flow = signal<Diagram | null>(null);
  protected readonly truncated = signal(false);
  protected readonly total = signal(0);
  protected readonly busy = signal(false);
  protected readonly error = signal('');
  private readonly preferred = computed(() => {
    const systems = this.session.systems();
    return systems.includes('cedarline') ? 'cedarline' : systems[0] ?? '';
  });

  constructor() {
    effect(() => {
      const p = this.preferred();
      if (p && !untracked(this.system)) this.system.set(p);
    });
    effect(() => {
      const system = this.system(), sources = this.sources();
      if (system) untracked(() => void this.load(system, sources));
    });
  }

  private async load(system: string, sources: boolean): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      const f = await fetchFlow(system, sources);
      this.flow.set(f);
      this.truncated.set(!!f.truncated);
      this.total.set(f.total ?? f.nodes.length);
    } catch (err) {
      this.error.set(`The flow could not be drawn (${err}).`);
      this.flow.set(null);
    } finally {
      this.busy.set(false);
    }
  }
}
