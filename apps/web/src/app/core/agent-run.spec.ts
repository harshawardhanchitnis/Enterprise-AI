import { type Run, apply, newRun } from './agent-run.service';

/** Feed events to the reducer in order, as the stream would. */
function play(events: [string, unknown][], start: Run = newRun('What breaks if owners.telephone changes?')): Run {
  return events.reduce((run, [event, data]) => apply(run, event, data), start);
}

const plan = {
  source: 'model',
  rationale: 'Find the column, then walk its dependents.',
  steps: [
    { id: 's1', agent: 'code_analyst', goal: 'Find the code that reads the column', status: 'pending' },
    { id: 's2', agent: 'impact_analyst', goal: 'Walk the dependency graph', status: 'pending' },
    { id: 's3', agent: 'data_analyst', goal: 'Count the rows', status: 'pending' },
  ],
};

describe('agent run reducer', () => {
  it('builds the plan and tracks a step through its tool calls to its finding', () => {
    const run = play([
      ['start', { thread_id: 't-1' }],
      ['plan', plan],
      ['step', { step: 's1', agent: 'code_analyst' }],
      ['tool_call', { step: 's1', tool: 'search', args: { query: 'telephone' } }],
      ['tool_result', { step: 's1', tool: 'search', args: { query: 'telephone' }, ok: true, summary: '4 passages', cites: ['S1', 'S2'] }],
      ['finding', { step: 's1', text: 'OwnerController validates it [S1].', how: 'model' }],
    ]);

    expect(run.threadId).toBe('t-1');
    expect(run.planSource).toBe('model');
    expect(run.steps.map((s) => s.id)).toEqual(['s1', 's2', 's3']);
    const s1 = run.steps[0];
    expect(s1.status).toBe('done');
    expect(s1.running).toBe(false);
    expect(s1.tools).toHaveLength(1);
    expect(s1.tools[0]).toMatchObject({ tool: 'search', pending: false, summary: '4 passages' });
    expect(s1.finding?.text).toContain('[S1]');
  });

  it('names the specialist that is working', () => {
    const run = play([['plan', plan], ['step', { step: 's2', agent: 'impact_analyst' }]]);
    expect(run.phase).toBe('Impact Analyst is working on s2…');
    expect(run.steps[1].running).toBe(true);
  });

  it('replaces the pending tool row of the same tool, newest first', () => {
    const run = play([
      ['plan', plan],
      ['tool_call', { step: 's1', tool: 'search', args: { query: 'a' } }],
      ['tool_call', { step: 's1', tool: 'search', args: { query: 'b' } }],
      ['tool_result', { step: 's1', tool: 'search', args: { query: 'b' }, ok: true, summary: 'second' }],
    ]);
    expect(run.steps[0].tools.map((t) => [t.args['query'], t.pending])).toEqual([['a', true], ['b', false]]);
  });

  it('on a replan keeps finished steps, adds the new ones and marks dropped steps', () => {
    const run = play([
      ['plan', plan],
      ['finding', { step: 's1', text: 'done', how: 'model' }],
      ['replan', {
        reason: ['the graph and the database disagree'],
        added: [{ id: 's4', agent: 'data_analyst', goal: 'Check the column in the database', status: 'pending' }],
        dropped: ['s2'],
        how: 'model',
      }],
    ]);
    expect(run.steps.map((s) => [s.id, s.status])).toEqual([
      ['s1', 'done'], ['s4', 'pending'], ['s3', 'pending'], ['s2', 'dropped'],
    ]);
    expect(run.replans).toHaveLength(1);
  });

  it('pauses for approval and resumes when the ticket is filed', () => {
    const paused = play([
      ['plan', plan],
      ['approval_required', { request_id: 'req-7' }],
      ['done', { waiting_for_approval: true }],
    ]);
    expect(paused).toMatchObject({ approvalId: 'req-7', paused: true, running: false, next: ['await_approval'] });

    const filed = play([['ticket', { id: 'CHG-1' }]], { ...paused, running: true });
    expect(filed.paused).toBe(false);
    expect(filed.approvalVersion).toBeGreaterThan(paused.approvalVersion);
  });

  it('ends with the answer and says when it was not verified', () => {
    const answer = { verified: false, text: 'Unclear [S1].' };
    const run = play([['plan', plan], ['answer', answer], ['done', {}]]);
    expect(run.running).toBe(false);
    expect(run.answer).toEqual(answer);
    expect(run.phase).toBe('Finished, not verified');
    expect(run.seconds).toBeGreaterThanOrEqual(0);
  });

  it('stops on an error and on a refusal by the input guard', () => {
    expect(play([['error', { message: 'model timed out' }]])).toMatchObject({ running: false, error: 'model timed out' });
    expect(play([['done', { blocked: true, message: 'refused' }]])).toMatchObject({
      running: false, error: 'refused', phase: 'Refused by the input guard',
    });
  });

  it('ignores events it does not know', () => {
    const run = newRun('q');
    expect(apply(run, 'heartbeat', {})).toBe(run);
  });
});
