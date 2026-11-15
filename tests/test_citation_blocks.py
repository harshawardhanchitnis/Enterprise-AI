"""Source-code reproduction has a block attribution, not one citation per source line."""

from eai.answer.citations import check_citations
from eai.models import Passage


def handles():
    return {'S1': Passage(id='p1', source='test', path='query.sql', layer='data', kind='view',
                          language='sql', symbol='sample', start_line=1, end_line=30, text='source')}


def test_cited_code_block_counts_as_one_attributed_unit_and_ignores_literal_handles():
    text = 'The actual query definition is shown here [S1]:\n```sql\n' + (
        "SELECT 'literal [S99]' AS descriptive_column;\n" * 20) + '```'
    result = check_citations(text, handles())
    assert result['valid'] and result['coverage'] == 1.0 and result['claims'] == 2
    assert [c['handle'] for c in result['cited']] == ['S1']


def test_uncited_code_is_not_silently_accepted_and_unknown_attribution_is_rejected():
    uncited = check_citations('```sql\nSELECT COUNT(*) FROM some_table;\n```', handles())
    assert uncited['claims'] == 1 and uncited['coverage'] == 0
    unknown = check_citations('The actual definition is reproduced [S99]:\n```sql\nSELECT 1;\n```', handles())
    assert not unknown['valid'] and unknown['unknown'] == ['S99']
