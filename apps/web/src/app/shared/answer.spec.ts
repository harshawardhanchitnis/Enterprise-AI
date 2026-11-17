import { TestBed } from '@angular/core/testing';
import { Answer, linkCitations, renderAnswer } from './answer';

describe('linkCitations', () => {
  it('turns one handle into a citation link', () => {
    expect(linkCitations('Owners are validated [S3].')).toBe('Owners are validated [S3](#cite-S3).');
  });

  it('splits a group into one link per handle, with commas or semicolons', () => {
    expect(linkCitations('See [S2, S4; Q1].')).toBe('See [S2](#cite-S2)[S4](#cite-S4)[Q1](#cite-Q1).');
  });

  it('leaves brackets that are not handles alone', () => {
    const text = 'An array [0], a note [see below], [X1] and [S] stay as they are.';
    expect(linkCitations(text)).toBe(text);
  });
});

describe('renderAnswer', () => {
  it('renders Markdown with the citation chips as anchors', () => {
    const html = renderAnswer('**Yes** — the validator runs first [S1].');
    expect(html).toContain('<strong>Yes</strong>');
    expect(html).toContain('<a href="#cite-S1">S1</a>');
  });

  it('treats a missing text as empty', () => {
    expect(renderAnswer(undefined as unknown as string)).toBe('');
  });
});

describe('Answer', () => {
  async function render(text: string) {
    const fixture = TestBed.createComponent(Answer);
    fixture.componentRef.setInput('text', text);
    await fixture.whenStable();
    return fixture;
  }

  it('emits the handle when a citation chip is clicked', async () => {
    const fixture = await render('Checked by the validator [S2, Q1].');
    const cited: string[] = [];
    fixture.componentInstance.cite.subscribe((h) => cited.push(h));

    const links = fixture.nativeElement.querySelectorAll('a[href^="#cite-"]') as NodeListOf<HTMLAnchorElement>;
    expect(links.length).toBe(2);
    links[1].click();
    expect(cited).toEqual(['Q1']);
  });

  it('opens web links in a new tab instead of navigating the app', async () => {
    const open = vi.spyOn(window, 'open').mockReturnValue(null);
    const fixture = await render('See [the docs](https://example.org/guide).');
    (fixture.nativeElement.querySelector('a') as HTMLAnchorElement).click();
    expect(open).toHaveBeenCalledWith('https://example.org/guide', '_blank', 'noopener,noreferrer');
    open.mockRestore();
  });
});
