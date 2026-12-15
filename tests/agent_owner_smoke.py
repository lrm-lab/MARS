"""Synthetic host identity and receipt boundary, no network or browser authority."""
from dataclasses import replace
from unittest import main, TestCase
from unittest.mock import Mock
from uuid import uuid4

from private_owner_smoke import B
from ledger.agent_owner import Binding, Receipt, require_migration, source_status, verify_owner


class Policy(TestCase):
    def setUp(self):
        self.b = Binding(**B)
        self.user = dict(sub="person", workspace_id=self.b.workspace, workspace_role="admin")
        self.info = dict(type="agent", sub=self.b.agent, workspace_id=self.b.workspace, owner_sub="person")
        self.fetch = Mock(return_value=self.info)
        self.session = dict(human_issuer=self.b.issuer, human=self.user, live_userinfo=self.fetch)

    def test_live_every_time(self):
        verify_owner(self.b, **self.session)
        for mismatch in (dict(owner_sub="new"), dict(owner_sub=None), dict(type="user"),
                         dict(iss="https://other.test/oidc"), dict(workspace_id="other"), dict(sub="other")):
            self.fetch.return_value = {**self.info, **mismatch}
            with self.assertRaises(PermissionError):
                verify_owner(self.b, **self.session)
        for missing in (None, {k:v for k,v in self.info.items() if k != "owner_sub"}):
            self.fetch.return_value = missing
            with self.assertRaises(PermissionError):
                verify_owner(self.b, **self.session)
        self.fetch.side_effect = PermissionError("expired")
        with self.assertRaises(PermissionError):
            verify_owner(self.b, **self.session)
        self.assertEqual(self.fetch.call_count, 10)

    def test_two_agents_stop_and_confirmation(self):
        second = replace(self.b, agent=str(uuid4()))
        def lookup(target):
            return {**self.info, "sub": target.agent}
        self.session["live_userinfo"] = lookup
        verify_owner(second, **self.session)
        stop = Receipt(self.b, "private", 4, "stopped")
        require_migration(self.b, 4, 4, stop, **self.session)
        for receipt in (None, replace(stop, binding=second), replace(stop, source="team"),
                        replace(stop, revision=2), replace(stop, phase="running")):
            with self.assertRaises(PermissionError):
                require_migration(self.b, 4, 4, receipt, **self.session)
        with self.assertRaises(PermissionError):
            require_migration(self.b, 4, 3, stop, **self.session)
        with self.assertRaises(PermissionError):
            verify_owner(replace(self.b, issuer="https://different.test/oidc"), **self.session)

    def test_separate_host_receipts(self):
        for source in ("private", "team"):
            for selected in ("native", "mars"):
                other = "mars" if selected == "native" else "native"
                r = Receipt(self.b, source, 4, "restart_required", other)
                def state(receipt):
                    return source_status(self.b, source, selected, 4, receipt)
                self.assertEqual(state(None)["phase"], "unknown")
                self.assertEqual(state(r)["active"], other)
                self.assertEqual(state(replace(r, phase="failed"))["phase"], "failed")
                self.assertEqual(state(replace(r, phase="running"))["phase"], "unconfirmed")
                self.assertEqual(state(replace(r, phase="running", active=selected))["phase"], "effective")
                self.assertEqual(state(replace(r, phase="stopped"))["phase"], "paused")
                self.assertEqual(state(replace(r, revision=5))["phase"], "unknown")
                self.assertEqual(state(replace(r, source="team" if source=="private" else "private"))["phase"], "unknown")


if __name__ == "__main__":
    main()
