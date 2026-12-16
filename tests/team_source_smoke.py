"""Synthetic server adapter and ordinary group authorization over loopback HTTP."""
from contextlib import closing, ExitStack
from json import dumps, load
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import main, TestCase
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scoped_smoke import scoped_server
from ledger.agent_owner import Receipt
from ledger.browser_spaces import BrowserSpaces, PERSONAL_SPACES
from ledger.scoped import SpaceCatalog


def uid():
    return str(uuid4())


class AgentSessions:
    def __init__(self):
        self.workspace, self.owner, self.a, self.b = uid(), uid(), uid(), uid()
        self.issuer = 'https://login.example.test/oidc'
        self.user = dict(workspace_id=self.workspace, sub=self.owner, workspace_role='admin')
        self.info = {}
        self.restart = True
        self.phase = 'restart_required'

    def candidates(self, issuer, workspace, owner):
        return {self.a:'Alex', self.b:'Alex'}

    def live_userinfo(self, target):
        if self.info is None:
            raise TimeoutError()
        return {**dict(type='agent', sub=target.agent, iss=self.issuer, workspace_id=self.workspace,
                       owner_sub=self.owner), **self.info}

    def restart_required(self, target, source, space):
        return self.restart

    def receipt(self, target, revision):
        if not revision:
            return None
        return Receipt(target, 'team', revision, self.phase, 'native')


class Choice(TestCase):
    def setUp(self):
        a = self.adapter = AgentSessions()
        contexts = ExitStack()
        self.addCleanup(contexts.close)
        self.catalog = SpaceCatalog(contexts.enter_context(TemporaryDirectory()))
        self.login = SimpleNamespace(verifier=SimpleNamespace(issuer=a.issuer),
                                     current=lambda _: a.user, team_sources=a)
        self.url = contexts.enter_context(scoped_server(self.catalog, browser_login=self.login))
        self.login.origin = self.url
        self.manager = BrowserSpaces(self.catalog, a.issuer, dict(workspace_id=a.workspace, sub='manager'))
        self.group = self.manager.create(dict(kind='shared', name='Design'))['space']
        self.manager.grant(self.group, dict(member=a.owner,role='read'))
        self.manager.grant(self.group, dict(kind='agent',member=a.a,role='read'))
        self.on = dict(revision=0, source='mars', space=self.group)

    def request(self, payload=None, agent=None, status=200, **headers):
        a = self.adapter
        req = Request(self.url+PERSONAL_SPACES+'?team='+(agent or a.a),
                      None if payload is None else dumps(payload).encode(),
                      {'Origin':self.url, 'Content-Type':'application/json', 'X-MARS-Member':a.user['sub'],
                       'X-MARS-Workspace':a.user['workspace_id'], **headers})
        try:
            response = urlopen(req,timeout=5)
        except HTTPError as error:
            response = error
        with response:
            result = load(response)
            self.assertEqual(response.status,status,result)
            return result

    def confirmed(self, data):
        return dict(data, confirmation=self.request(data)['confirmation'])

    def test_independent_sources_and_receipt(self):
        a = self.adapter
        grants = self.manager.members(self.group)
        self.assertEqual(len(self.request(agent='agents')['items']),2)
        self.assertEqual(self.request()['selected'],'native')
        save = self.confirmed(self.on)
        self.assertEqual(self.request()['revision'],0)
        result = self.request(save)
        self.assertEqual((result['selected'],result['active'],result['phase']),('mars','native','restart_required'))
        self.request(save,status=409)
        self.assertEqual(self.request(agent=a.b)['selected'],'native')
        self.assertEqual(self.request(agent=a.b)['items'],[])
        self.request(self.on,a.b,403)
        a.phase='running'
        self.assertEqual(self.request()['phase'],'unconfirmed')
        off = dict(source='native',space=None,revision=1)
        self.assertEqual(self.request(self.confirmed(off))['phase'],'effective')
        self.assertEqual(self.manager.members(self.group),grants)
        with closing(self.catalog.connect()) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM coforge_agent_settings').fetchone()[0],0)

    def test_unavailable_or_transferred(self):
        a = self.adapter
        save = self.confirmed(self.on)
        for invalid in [None,dict(owner_sub=None),dict(owner_sub=uid()),dict(workspace_id=uid()),
                        dict(sub=a.b),dict(type='user'),dict(iss='https://other.test/oidc')]:
            a.info = invalid
            self.request(status=403)
            self.request(save,status=403)
        a.info = {}
        self.assertEqual(self.request()['revision'],0)
        self.request(save)
        a.owner = uid()
        self.request(status=403)
        a.user['sub'] = a.owner
        self.assertNotIn(self.group,dumps(self.request()))
        self.assertEqual(self.request()['selected'],'native')
        self.login.team_sources = None
        self.assertEqual(self.request(agent='agents')['items'],[])
        self.request(status=403)

    def test_grants_and_preview_drift(self):
        a = self.adapter
        save = self.confirmed(self.on)
        a.restart=False
        self.request(save,status=409)
        a.restart=True
        self.manager.grant(self.group, dict(member=a.owner,role='write'))
        self.request(save,status=409)
        self.manager.grant(self.group, dict(member=a.owner,role='read'))
        self.manager.grant(self.group, dict(kind='agent',member=a.a,role='write'))
        self.request(save,status=409)
        self.manager.grant(self.group, dict(kind='agent',member=a.a,role=None))
        self.manager.grant(self.group, dict(kind='app_agent',member=a.a,role='read'))
        self.request(self.on,status=403)
        self.assertEqual(self.request()['items'],[])
        self.manager.grant(self.group, dict(kind='agent',member=a.a,role='read'))
        self.request(self.confirmed(self.on))
        self.manager.grant(self.group,dict(member=a.owner,role=None))
        data=self.request()
        self.assertTrue(data['revoked'])
        self.assertNotIn(self.group,dumps(data))
        self.assertIsNone(data['active'])
        self.request(dict(self.on,revision=1),status=403)
        self.request(self.confirmed(dict(source='native',space=None,revision=1)))

    def test_scope_and_paging(self):
        a=self.adapter
        self.request(self.on,status=412,**{'X-MARS-Workspace':uid()})
        self.request(self.on,status=412,**{'X-MARS-Member':uid()})
        self.request(self.on,status=403,Origin='https://other.test')
        self.request(dict(self.on,owner_sub=a.owner),status=400)
        foreign=BrowserSpaces(self.catalog,a.issuer,dict(workspace_id=uid(),sub=a.owner))
        other=foreign.create(dict(kind='shared',name='Design'))['space']
        foreign.grant(other,dict(kind='agent',member=a.a,role='read'))
        self.request(dict(self.on,space=other),status=403)
        with closing(self.catalog.connect()) as db, db:
            for _ in range(200):
                key,admin=uid(),uid()
                db.execute('INSERT INTO spaces VALUES(?,?,?,?)',(key,a.workspace,'shared',admin))
                db.execute('INSERT INTO browser_personal_spaces VALUES(?,?,?,?,?)',(key,a.issuer,a.workspace,admin,'Design'))
                db.execute('INSERT INTO browser_space_agents VALUES(?,?,?)',(key,a.a,'read'))
                db.execute('INSERT INTO browser_space_members VALUES(?,?,?)',(key,a.owner,'read'))
        first=self.request()
        second=self.request(agent=a.a+'&after='+first['nextAfter'])
        self.assertEqual(len(first['items']),200)
        self.assertEqual(len(second['items']),1)
        self.assertEqual(len({x['space'] for x in first['items']+second['items']}),201)
        self.assertNotIn(other,dumps(first)+dumps(second))


if __name__ == '__main__':
    main()
