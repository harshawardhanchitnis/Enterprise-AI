import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';

/** Line icons (24-unit grid, 1.8 stroke), drawn inline so they take the text colour. */
const PATHS: Record<string, string[]> = {
  overview: ['M3 3h7v9H3z', 'M14 3h7v5h-7z', 'M14 12h7v9h-7z', 'M3 16h7v5H3z'],
  ask: ['M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12z', 'M8.5 10.5h7', 'M8.5 13.5h4.5'],
  agents: ['M12 3a3 3 0 1 1 0 6 3 3 0 0 1 0-6z', 'M5 9.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z',
    'M19 9.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5z', 'M7.5 20a4.5 4.5 0 0 1 9 0', 'M2 20a3 3 0 0 1 4.5-2.6', 'M22 20a3 3 0 0 0-4.5-2.6'],
  workspaces: ['M3 4h8v7H3z', 'M13 4h8v4h-8z', 'M13 10h8v10h-8z', 'M3 13h8v7H3z'],
  map: ['M5 6a2 2 0 1 1 0 .1', 'M19 6a2 2 0 1 1 0 .1', 'M12 18a2 2 0 1 1 0 .1', 'M7 6h10', 'M6 8l5 8', 'M18 8l-5 8'],
  lineage: ['M6 3v12', 'M6 15a3 3 0 1 0 0 .1', 'M18 9a3 3 0 1 0 0-.1', 'M18 12c0 4-6 3-11 6'],
  data: ['M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z', 'M4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6', 'M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3'],
  memory: ['M6 3h12v18l-6-4-6 4z'],
  signout: ['M15 4h4v16h-4', 'M10 17l5-5-5-5', 'M15 12H3'],
  send: ['M4 12l16-8-6 16-2.5-6.5z', 'M11.5 13.5L20 4'],
  stop: ['M7 7h10v10H7z'],
  search: ['M11 4a7 7 0 1 1 0 14 7 7 0 0 1 0-14z', 'M20 20l-4-4'],
  sparkle: ['M12 3l2 5.5L19.5 10 14 12l-2 5.5L10 12 4.5 10 10 8.5z', 'M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z'],
  check: ['M5 12.5l4.5 4.5L19 7'],
  thumbUp: ['M7 10v11H3V10z', 'M7 10l4-7c1.7 0 2.7 1.2 2.4 2.8L13 9h5.6a2 2 0 0 1 2 2.4l-1.4 7.4a2 2 0 0 1-2 1.6H7'],
  thumbDown: ['M7 14V3H3v11z', 'M7 14l4 7c1.7 0 2.7-1.2 2.4-2.8L13 15h5.6a2 2 0 0 0 2-2.4l-1.4-7.4a2 2 0 0 0-2-1.6H7'],
  x: ['M6 6l12 12', 'M18 6L6 18'],
  alert: ['M12 3l10 18H2z', 'M12 10v5', 'M12 18v.1'],
  clock: ['M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18z', 'M12 7v5l3.5 2'],
  download: ['M12 4v11', 'M7 10l5 5 5-5', 'M4 20h16'],
  back: ['M15 5l-7 7 7 7'],
  refresh: ['M20 11a8 8 0 1 0-2.3 5.7', 'M20 4v7h-7'],
  shield: ['M12 3l8 3v6c0 4.5-3.4 8.1-8 9-4.6-.9-8-4.5-8-9V6z', 'M8.5 12l2.5 2.5 4.5-4.5'],
  book: ['M4 5a2 2 0 0 1 2-2h14v16H6a2 2 0 0 0-2 2z', 'M4 19V5'],
  bolt: ['M13 2L4 14h7l-1 8 9-12h-7z'],
  layers: ['M12 3l9 5-9 5-9-5z', 'M3 13l9 5 9-5', 'M3 17.5l9 5 9-5'],
  user: ['M12 4a4 4 0 1 1 0 8 4 4 0 0 1 0-8z', 'M4 21a8 8 0 0 1 16 0'],
  play: ['M7 4l13 8-13 8z'],
  arrow: ['M5 12h14', 'M13 6l6 6-6 6'],
  link: ['M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1', 'M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1'],
};

@Component({
  selector: 'eai-icon',
  changeDetection: ChangeDetectionStrategy.OnPush,
  // No `styles` here or in Mark: two components in one file with the same inline styles make the Angular
  // CLI (21.2) leave a stylesheet build open, so `ng build` never exits. Host style and SVG size do the job.
  host: { 'aria-hidden': 'true', style: 'display: inline-flex; flex: none', '[style.width.px]': 'size()', '[style.height.px]': 'size()' },
  template: `<svg width="100%" height="100%" viewBox="0 0 24 24" fill="none" stroke="currentColor" [attr.stroke-width]="stroke()"
                  stroke-linecap="round" stroke-linejoin="round">
    @for (d of paths(); track $index) { <path [attr.d]="d" /> }
  </svg>`,
})
export class Icon {
  readonly name = input.required<string>();
  readonly size = input(18);
  readonly stroke = input(1.8);
  protected readonly paths = computed(() => PATHS[this.name()] ?? []);
}

/** The brand mark: a gold diamond cut into a navy one. */
@Component({
  selector: 'eai-mark',
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: { 'aria-hidden': 'true', style: 'display: inline-flex; flex: none', '[style.width.px]': 'size()', '[style.height.px]': 'size()' },
  template: `<svg width="100%" height="100%" viewBox="0 0 64 64"><path d="M32 6 56 32 32 58 8 32Z" fill="#c9a227"/>
    <path d="M32 17 45 32 32 47 19 32Z" fill="#0a1f47"/><path d="M32 25 38 32 32 39 26 32Z" fill="#ead28a"/></svg>`,
})
export class Mark {
  readonly size = input(28);
}
