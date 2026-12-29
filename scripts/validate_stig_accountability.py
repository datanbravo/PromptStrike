"""Validate the reviewer-controlled final-implementation deliverables."""
import csv
import json
from pathlib import Path
import re
import sys

APPLICATION = {
    '222399','222400','222403','222404','222425','222430','222432',
    '222522','222536','222542','222543','222550','222551','222554',
    '222555','222577','222578','222585','222588','222589','222596',
    '222601','222602','222604','222607','222608','222609','222612',
    '222620','222642','222643','222658','222659','222662',
}
CONTAINER = {'233096','233118','233185','233220','233224','233289','233290','278968'}
FINDINGS = {'Open','Not Reviewed','Not a Finding','Not Applicable'}
OUTCOMES = {'PASS','FAIL','ERROR','SKIPPED'}


def validate(directory):
    directory=Path(directory)
    data=json.loads((directory/'STIG_CONTROL_REGISTRY.json').read_text())
    controls=data['controls']
    expected={'V-'+n for n in APPLICATION | CONTAINER}
    ids=[c['control_id'] for c in controls]
    assert len(ids)==len(set(ids))==42 and set(ids)==expected, 'Expected exactly the 42 SRS controls'
    assert re.fullmatch(r'[a-f0-9]{40}',data['reviewed_source_commit']), 'Pin the reviewed source'
    release=data['release_commit']
    assert release is None or re.fullmatch(r'[a-f0-9]{40}',release), 'Invalid release commit'
    for c in controls:
        vid=c['control_id']
        kind='application' if vid[2:] in APPLICATION else 'container'
        assert c['benchmark']==kind and c['benchmark_version']==data['benchmarks'][kind]['version'], vid
        assert c['rule_id'].startswith('SV-'+vid[2:]+'r') and c['rule_id'].endswith('_rule'), vid
        for key in ('applicability','evidence_owner','remediation_owner','finding_scope','rationale','missing_evidence','closure_criteria'):
            assert c[key].strip(), (vid,key)
        assert c['finding_status'] in FINDINGS, vid
        if c['finding_status']!='Not Reviewed':
            assert c['reviewer'] and c['reviewed_at'] and c['evidence_refs'], 'A finding decision requires reviewer/date/evidence: '+vid
        for observation in c['machine_observations']:
            assert observation['outcome'] in OUTCOMES and observation['case_count']>0 and observation['scope'], vid
        if c['finding_status']=='Not a Finding':
            assert c.get('full_check_evidence') and c.get('decision_rationale'), 'Scoped machine PASS cannot close a finding: '+vid
        if c['finding_status']=='Not Applicable':
            assert c.get('boundary_evidence') and c.get('decision_rationale'), 'N/A requires affirmative boundary evidence: '+vid
    with (directory/'STIG_REVIEW_MATRIX.csv').open(newline='') as f:
        rows=list(csv.DictReader(f))
    assert len(rows)==42 and [r['control_id'] for r in rows]==ids, 'CSV inventory/order mismatch'
    for row,c in zip(rows,controls):
        for key in ('benchmark_version','rule_id','evidence_owner','remediation_owner','finding_status','finding_scope','applicability','rationale','closure_criteria'):
            assert row[key]==c[key], 'CSV/registry disagreement: '+c['control_id']+' '+key
        assert row.get('followup_branch_review','')==c.get('followup_branch_review',''), 'Branch review note mismatch: '+c['control_id']
    return data


if __name__=='__main__':
    default=Path(__file__).resolve().parents[1]/'Documents/Subsystem3_Team10/Final_Implementation'
    try:
        data=validate(sys.argv[1] if len(sys.argv)>1 else default)
    except (AssertionError,KeyError,ValueError,OSError) as error:
        raise SystemExit('Invalid STIG accountability deliverable: '+str(error))
    counts={s:sum(c['finding_status']==s for c in data['controls']) for s in sorted(FINDINGS)}
    print('Validated 42 controls (34 application + 8 container): '+json.dumps(counts,sort_keys=True))
