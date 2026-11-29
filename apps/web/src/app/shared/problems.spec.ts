import { problemView } from './problems';

describe('problemView', () => {
  it('shortens a failed quote and keeps the raw words, without escaped line breaks', () => {
    const v = problemView('These quoted words are not in the excerpt they cite: [S15] "column telephone\\n\\tdataType: '
      + 'string\\n\\tlineageTag: 0fe01730-7566". Quote the excerpt exactly, cite the excerpt that shows the claim, or remove the claim.');
    expect(v.short).toBe('A quote does not match the excerpt it cites (S15): it must be copied exactly, or the statement removed.');
    expect(v.detail).toContain('"column telephone dataType: string lineageTag: 0fe01730-7566"');
    expect(v.detail).not.toContain('\\n');
  });

  it('leaves a short problem as it is and folds a long one', () => {
    expect(problemView('The answer cites no evidence at all.')).toEqual({ short: 'The answer cites no evidence at all.', detail: null });
    const long = 'The claim that '.concat('the owner table '.repeat(20), 'is refreshed hourly is not supported by [S3].');
    const v = problemView(long);
    expect(v.short.endsWith('…')).toBe(true);
    expect(v.short.length).toBeLessThanOrEqual(171);
    expect(v.detail).toBe(long);
  });
});
