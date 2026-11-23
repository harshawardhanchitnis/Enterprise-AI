import { TestBed } from '@angular/core/testing';
import { ApprovalInbox } from './approval-inbox';
import type { ActionRequest, User } from '../../core/api';

function request(id: string, thread: string, by: string): ActionRequest {
  return {
    id, thread_id: thread, tool: 'file_ticket', payload_hash: 'h', status: 'pending', requested_by: by,
    approved_by: null, approved_hash: null, reason: null, result: null,
    created_at: '2026-11-23T10:00:00+00:00', updated_at: '2026-11-23T10:00:00+00:00',
    payload: { title: `Ticket ${id}`, summary: 's', priority: 'medium', affected: [], evidence: [] },
  } as unknown as ActionRequest;
}

async function render(user: User | null, requests: ActionRequest[], current?: string) {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ requests }), { status: 200 }));
  vi.stubGlobal('fetch', fetch);
  const fixture = TestBed.createComponent(ApprovalInbox);
  fixture.componentRef.setInput('user', user);
  if (current) fixture.componentRef.setInput('current', current);
  await fixture.whenStable();
  // the list arrives after the fetch resolves
  await vi.waitFor(() => expect(fetch).toHaveBeenCalled());
  await new Promise((r) => setTimeout(r, 0));
  fixture.detectChanges();
  await fixture.whenStable();
  return { fixture, element: fixture.nativeElement as HTMLElement, fetch };
}

describe('Approval inbox', () => {
  afterEach(() => vi.unstubAllGlobals());

  const asha = { username: 'asha', display_name: 'Asha', roles: ['approver'] } as unknown as User;
  const ravi = { username: 'ravi', display_name: 'Ravi', roles: ['developer', 'data'] } as unknown as User;

  it('lets an approver open a run started in someone else\'s browser', async () => {
    const { fixture, element, fetch } = await render(asha, [request('APR-0002', 't-2', 'ravi')]);
    expect(String(fetch.mock.calls[0][0])).toBe('/api/approvals?status=pending');
    expect(element.textContent).toContain('Ticket APR-0002');
    expect(element.textContent).toContain('requested by ravi');
    const opened: string[] = [];
    fixture.componentInstance.openRun.subscribe((t) => opened.push(t));
    const button = [...element.querySelectorAll('button')].find((b) => b.textContent?.includes('Review'))!;
    button.click();
    expect(opened).toEqual(['t-2']);
  });

  it('shows a requester their own pending request without offering to approve it', async () => {
    const { element } = await render(ravi, [request('APR-0003', 't-3', 'ravi')]);
    expect(element.textContent).toContain('requested by your run');
    expect(element.textContent).not.toContain('Review');
    expect(element.textContent).toContain('Open');
  });

  it('leaves out the request already on screen, and shows nothing when the list is empty', async () => {
    const { element } = await render(asha, [request('APR-0004', 't-4', 'ravi')], 'APR-0004');
    expect(element.querySelector('.inbox')).toBeNull();
  });
});
