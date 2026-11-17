import { ChangeDetectionStrategy, Component, computed, effect, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { type Citations, fetchPassage } from '../core/api';
import { LineageView } from './lineage-view';

/** "Trace a cited source": pick one of the answer's citations and see where it comes from and what it feeds. */
@Component({
  selector: 'eai-answer-trace',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [FormsModule, LineageView],
  template: `
    <details (toggle)="opened.set($any($event.target).open)">
      <summary>Trace a cited source</summary>
      <label class="field">Source
        <select aria-label="Cited source" [ngModel]="passage()" (ngModelChange)="chosen.set($event)">
          @for (c of citations(); track c.handle) { <option [value]="c.passage_id">[{{ c.handle }}] {{ c.symbol }}</option> }
        </select>
      </label>
      @if (message()) { <p class="hint">{{ message() }}</p> }
      @if (opened() && target()) { <eai-lineage-view [initialId]="target()" [compact]="true" /> }
    </details>
  `,
  styles: [':host { display: block; margin-top: 12px; padding-top: 10px; border-top: 1px dashed var(--line); } label { max-width: 520px; margin-bottom: 10px; }'],
})
export class AnswerTrace {
  readonly citations = input.required<Citations['cited']>();
  protected readonly chosen = signal<string | null>(null);
  protected readonly passage = computed(() => this.chosen() ?? this.citations()[0]?.passage_id ?? '');
  protected readonly opened = signal(false);
  protected readonly target = signal('');
  protected readonly message = signal('');

  constructor() {
    effect(() => {
      const id = this.passage();
      if (!this.opened() || !id) return;
      this.target.set('');
      this.message.set('');
      fetchPassage(id)
        .then((p) => {
          this.target.set(p.node_id ?? '');
          if (!p.node_id) this.message.set('This source has no graph object. Choose another cited source.');
        })
        .catch((e: unknown) => this.message.set(String(e)));
    });
  }
}
