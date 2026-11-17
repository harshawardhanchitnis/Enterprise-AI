import { Component, input } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap } from '@angular/router';
import { By } from '@angular/platform-browser';
import { ChatService, type ChatMessage } from '../../core/chat.service';
import { LineageView } from '../../shared/lineage-view';
import { Ask } from './ask';

@Component({ selector: 'eai-lineage-view', template: '' })
class DiagramStub {
  readonly systems = input<string[]>([]);
  readonly initialSystem = input('');
  readonly initialId = input('');
  readonly fixedSystem = input(false);
}

const base: ChatMessage = {
  role: 'assistant', content: 'The invoice table stores invoice headers [S1].', passages: [],
  citations: { cited: [], unknown: [], claims: 1, cited_claims: 1, coverage: 1, valid: true,
    support: { status: 'unsupported', problems: ['The cited excerpt does not support the total.'] } },
  coverage: { status: 'partial', requested: 10, selected: 10, covered: 8, missing_assets: ['dw.calendar', 'dw.depot'] },
  discovery: { intent: 'table_inventory', returned_assets: 10, available_assets: 12,
    selection_basis: 'Selected using documented dependencies and reporting use.' },
};

describe('Ask answer scope and support notices', () => {
  beforeEach(() => {
    HTMLElement.prototype.scrollIntoView = vi.fn();
    TestBed.configureTestingModule({ imports: [Ask],
      providers: [{ provide: ActivatedRoute, useValue: { snapshot: { queryParamMap: convertToParamMap({}) } } }],
    }).overrideComponent(Ask, { remove: { imports: [LineageView] }, add: { imports: [DiagramStub] } });
  });

  async function render(message: ChatMessage) {
    const chat = TestBed.inject(ChatService);
    chat.messages.set([message]);
    chat.selected.set(0);
    const fixture = TestBed.createComponent(Ask);
    await fixture.whenStable();
    return fixture;
  }

  it('shows an incomplete answer and missing assets without treating scope as verification', async () => {
    const fixture = await render(base);
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.answer-incomplete')?.textContent).toContain('8 of 10');
    expect(element.querySelector('.evidence-selection')?.textContent).toContain('documented dependencies');
    expect(element.querySelector('.answer-coverage')?.textContent).toContain('dw.calendar, dw.depot');
    expect(element.querySelector('.cite-check.bad')?.textContent).toContain('Some claims lack support');
    expect(element.textContent).toContain('The cited excerpt does not support the total.');
  });

  it('keeps a complete scope separate from an unsupported citation review', async () => {
    const fixture = await render({ ...base,
      coverage: { status: 'complete', requested: 10, selected: 10, covered: 10, missing_assets: [] },
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.answer-incomplete')).toBeNull();
    expect(element.querySelector('.answer-coverage')?.textContent).toContain('10 of 10');
    expect(element.querySelector('.cite-check.bad')).not.toBeNull();
  });

  it('passes a focused asset to the inline diagram while locking the estate', async () => {
    const fixture = await render({ ...base, architecture: { system: 'dispatch', target: 'data:table:dispatch.dw.shipments' } });
    const diagram = fixture.debugElement.query(By.directive(DiagramStub)).componentInstance as DiagramStub;
    expect(diagram.initialId()).toBe('data:table:dispatch.dw.shipments');
    expect(diagram.initialSystem()).toBe('dispatch');
    expect(diagram.fixedSystem()).toBe(true);
  });

  it('renders legacy answers without optional coverage metadata', async () => {
    const fixture = await render({ ...base, coverage: undefined, discovery: undefined });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.answer-coverage')).toBeNull();
    expect(element.querySelector('.evidence-selection')).toBeNull();
    expect(element.querySelector('.cite-check.bad')).not.toBeNull();
  });

  it('does not invent zero counts when the coverage notice has no counters', async () => {
    const fixture = await render({ ...base, coverage: { status: 'partial' } });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.answer-incomplete')?.textContent).toContain('Partial answer.');
    expect(element.querySelector('.answer-coverage')?.textContent).toContain('partial');
    expect(element.querySelector('.answer-coverage')?.textContent).not.toContain('0 of 0');
  });
});
