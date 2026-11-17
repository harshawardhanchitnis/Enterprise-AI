import { ChangeDetectionStrategy, Component, ViewEncapsulation, computed, input, output } from '@angular/core';
import { marked } from 'marked';

// A handle ([S3], or [Q1] for a query result) or a group of them ([S2, S4]); each becomes its own clickable chip.
const GROUP = /\[([SQ]\d+(?:\s*[,;]\s*[SQ]\d+)*)\]/g;

/** Markdown with every citation handle turned into a chip that selects its source. */
export function linkCitations(text: string): string {
  return text.replace(GROUP, (_, group: string) =>
    group.split(/\s*[,;]\s*/).map((h) => `[${h}](#cite-${h})`).join(''));
}

/** The answer text as HTML. Angular's sanitiser cleans it when it is bound to innerHTML. */
export function renderAnswer(text: string): string {
  return marked.parse(linkCitations(text ?? ''), { async: false, gfm: true, breaks: false }) as string;
}

@Component({
  selector: 'eai-answer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  host: { class: 'answer', '(click)': 'onClick($event)' },
  template: `<div [innerHTML]="html()"></div>`,
  styles: [`
    .answer { display: block; color: var(--ink); font-size: 14.5px; line-height: 1.62; overflow-wrap: anywhere; }
    .answer p { margin: 0 0 10px; }
    .answer p:last-child { margin-bottom: 0; }
    .answer ul, .answer ol { margin: 4px 0 10px; padding-left: 22px; }
    .answer li { margin: 3px 0; }
    .answer h1, .answer h2, .answer h3, .answer h4 { font-size: 15px; margin: 14px 0 6px; }
    .answer pre { margin: 8px 0 12px; }
    .answer table { border-collapse: collapse; margin: 8px 0 12px; font-size: 13px; display: block; overflow-x: auto; }
    .answer th, .answer td { border: 1px solid var(--line); padding: 5px 9px; text-align: left; }
    .answer th { background: var(--blue-50); color: var(--navy-800); }
    .answer blockquote { margin: 8px 0; padding: 4px 12px; border-left: 3px solid var(--gold-400); color: var(--ink-2); }
    .answer em:only-child { color: var(--muted); }
    .answer a[href^='#cite-'] {
      display: inline-flex; align-items: center; height: 19px; padding: 0 6px; margin: 0 1px; border-radius: 6px;
      font-size: 11px; font-weight: 700; text-decoration: none; vertical-align: 1px; color: var(--gold-700);
      background: var(--gold-100); border: 1px solid var(--gold-300); transition: background .12s, color .12s;
    }
    .answer a[href^='#cite-']:hover { background: var(--gold-400); color: var(--navy-950); border-color: var(--gold-500); }
  `],
})
export class Answer {
  readonly text = input('');
  readonly cite = output<string>();
  protected readonly html = computed(() => renderAnswer(this.text()));

  protected onClick(event: MouseEvent): void {
    const link = (event.target as HTMLElement | null)?.closest('a');
    if (!link) return;
    const href = link.getAttribute('href') ?? '';
    event.preventDefault();
    if (href.startsWith('#cite-')) {
      event.stopPropagation();
      this.cite.emit(href.slice(6));
    } else if (/^https?:/i.test(href)) {
      window.open(href, '_blank', 'noopener,noreferrer');
    }
  }
}
