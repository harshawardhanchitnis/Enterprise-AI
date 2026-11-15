"""A separately frozen smoke assessment of the application's existing free primary model.

No provider/model is selected from results. No fallback mixing, paid models or answer-cache data.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path

import run_sources_evaluation as snapshots

from eai.config import PROJECT_ROOT, load_settings
from eai.eval.sources_eval import FILES, run_answers


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--plan', required=True, type=Path)
    p.add_argument('--out', required=True, type=Path)
    p.add_argument('--final', action='store_true')
    args = p.parse_args()
    if not args.final:
        p.error('Fresh questions require --final; do not tune after these results.')
    plan = json.loads(args.plan.read_text(encoding='utf-8'))
    cases = plan['cases']
    if not cases or any(c['split'] != 'heldout' for c in cases):
        p.error('This assessment uses the complete fresh held-out plan.')
    args.out.mkdir(parents=True, exist_ok=False)
    out = args.out.resolve()
    case_file = out / 'cases.jsonl'
    case_file.write_text(''.join(json.dumps(c, ensure_ascii=False) + '\n' for c in cases), encoding='utf-8')
    state = out / 'state'
    state.mkdir()
    cfg = load_settings()  # the existing configured credentials; never recorded or printed
    primary = cfg.llm.models[0]
    model_id = primary.split(':', 1)[1]
    cfg = replace(cfg, llm=replace(cfg.llm, provider='free', models=[primary], fallback_models=[]),
                  agents=replace(cfg.agents, checkpoints='memory', control_db=state / 'control.db',
                                 approval_key=state / 'approval.key', change_desk=state / 'desk.db'))
    frozen, historic = snapshots.code_snapshot(), snapshots.historic_artifacts()
    extra = {str(args.plan.resolve()): snapshots.digest(args.plan),
             str(Path(__file__).resolve()): snapshots.digest(Path(__file__))}
    snapshot = {'created_at': datetime.now(UTC).isoformat(), 'purpose': __doc__,
                'plan': plan, 'extra_file_sha256': extra, 'code_and_case_sha256': frozen,
                'historical_artifacts_sha256': historic, 'case_sha256': snapshots.digest(case_file),
                'llm': asdict(cfg.llm), 'retrieval': asdict(cfg.retrieval), 'guard': asdict(cfg.guard),
                'tool_calls_per_step': cfg.agents.max_tool_calls,
                'tool_calls_per_run': cfg.agents.max_tool_calls_per_run,
                'max_revisions': cfg.agents.max_revisions,
                'index_manifest': json.loads((cfg.index_dir / 'manifest.json').read_text(encoding='utf-8')),
                'graph_sha256': snapshots.digest(PROJECT_ROOT / 'data/graph.db'),
                'passages_sha256': snapshots.digest(cfg.index_dir / 'passages.jsonl'),
                'sandbox_sha256': {s: snapshots.digest(b.database) for s, b in cfg.sandboxes(built_only=True).items()}}
    snapshots.write(out / 'snapshot.json', snapshot)
    FILES.clear()
    FILES['configured_primary'] = case_file
    report = run_answers(cfg, 'configured_primary', 'c2', 'heldout')
    snapshots.write(out / 'answers.json', report)
    served = {m for row in report['rows'] for m in row.get('served_by', [])}
    unchanged = (snapshots.code_snapshot() == frozen and snapshots.historic_artifacts() == historic
                 and all(snapshots.digest(Path(name)) == digest for name, digest in extra.items()))
    complete = report['answered'] == report['cases'] and served <= {model_id} and unchanged
    snapshots.write(out / 'summary.json', {'status': 'complete' if complete else 'incomplete',
        'scope': 'Existing configured primary, five separately frozen questions; not a C1/C2 comparison or a global accuracy estimate.',
        'cases': report['cases'], 'answered': report['answered'], 'summary': report['summary'],
        'served_by': sorted(served), 'frozen_inputs_unchanged': unchanged,
        'historical_results_unchanged': snapshots.historic_artifacts() == historic})
    return int(not complete)


if __name__ == '__main__':
    raise SystemExit(main())
