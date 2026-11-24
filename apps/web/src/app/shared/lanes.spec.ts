import { boxLabel } from './lanes';

describe('lane box labels', () => {
  it('show a column by its table and name, and cut long names in the middle', () => {
    expect(boxLabel('cedarlinetempsample.bi.v_billing.gross_usd')).toBe('v_billing.gross_usd');
    expect(boxLabel('owners')).toBe('owners');
    const long = boxLabel('dw.fact_invoice_allocation_by_customer_segment_total');
    expect(long.length).toBe(30);
    expect(long).toContain('…');
    expect(long.endsWith('segment_total')).toBe(true);
  });
});
