import { initialsOf } from './shell';

describe('avatar initials', () => {
  it('ignore a parenthesised note and use two letters', () => {
    expect(initialsOf('Ravi (developer, data)')).toBe('RA');
    expect(initialsOf('Asha (approver)')).toBe('AS');
    expect(initialsOf('Harshawardhan Chitnis')).toBe('HC');
    expect(initialsOf('')).toBe('?');
  });
});
