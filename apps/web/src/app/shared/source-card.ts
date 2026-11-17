import { ChangeDetectionStrategy, Component, input } from '@angular/core';

/** One piece of evidence: its handle, layer and kind, the symbol, where it lives, and its text on demand. */
@Component({
  selector: 'eai-source-card',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { '[class.hl]': 'highlighted()', '[class.used]': 'cited()', '[attr.data-handle]': 'handle()' },
  template: `
    <div class="top">
      <span class="handle">{{ handle() }}</span>
      <span class="layer" [class]="'layer ' + layer()">{{ layer() }}</span>
      <span class="kind">{{ kind() }}</span>
      @if (score() !== null) { <span class="score" [attr.title]="scoreTitle()">{{ score()!.toFixed(3) }}</span> }
      @if (cited()) { <span class="cited" title="Cited in the answer">cited</span> }
    </div>
    <div class="symbol" [attr.title]="symbol()">{{ symbol() }}</div>
    <div class="loc" [attr.title]="idTitle()">{{ location() }}</div>
    <details [open]="highlighted() || open()">
      <summary>{{ textLabel() }}</summary>
      <pre>{{ text() }}</pre>
    </details>
  `,
  styles: [`
    :host { display: block; padding: 12px 14px; border-radius: 12px; background: var(--white); border: 1px solid var(--line);
      transition: border-color .15s, box-shadow .15s; scroll-margin: 12px; }
    :host(.used) { border-left: 3px solid var(--gold-500); }
    :host(.hl) { border-color: var(--gold-500); box-shadow: 0 0 0 3px rgba(201, 162, 39, .22); }
    .top { display: flex; align-items: center; gap: 7px; margin-bottom: 6px; }
    .handle { font-weight: 800; font-size: 12px; color: var(--gold-700); background: var(--gold-100); border: 1px solid var(--gold-300);
      border-radius: 6px; padding: 0 6px; height: 20px; display: inline-flex; align-items: center; }
    .kind { font-size: 12px; color: var(--muted); }
    .score { margin-left: auto; font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }
    .cited { margin-left: auto; font-size: 10.5px; font-weight: 700; text-transform: uppercase; letter-spacing: .06em; color: var(--gold-700); }
    .score + .cited { margin-left: 6px; }
    .symbol { font-weight: 650; font-size: 13px; color: var(--navy-900); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .loc { font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-bottom: 6px; }
    pre { font-size: 11.5px; max-height: 300px; }
  `],
})
export class SourceCard {
  readonly handle = input.required<string>();
  readonly layer = input('doc');
  readonly kind = input('');
  readonly symbol = input('');
  readonly location = input('');
  readonly text = input('');
  readonly textLabel = input('Excerpt');
  readonly score = input<number | null>(null);
  readonly scoreTitle = input('');
  readonly idTitle = input('');
  readonly cited = input(false);
  readonly highlighted = input(false);
  readonly open = input(false);
}
