"""Real loopback handler and DB, synthetic session and host. Run after portal build."""
from pathlib import Path
from subprocess import run
from team_source_smoke import Choice

root = Path(__file__).resolve().parents[1]
for width in (390, 1440):
    case = Choice()
    try:
        case.setUp()
        a = case.adapter
        run(['node', 'team-source.test.mjs', case.url, a.workspace, a.a, a.b, case.group, str(width)],
            check=True, cwd=root / 'portal')
        result = case.request()
        assert (result['revision'], result['selected']) == (2, 'native')
        assert case.request(agent=a.b)['revision'] == 0
    finally:
        case.doCleanups()
