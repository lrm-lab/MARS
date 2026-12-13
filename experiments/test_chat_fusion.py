"""Synthetic fixtures for the isolated six-lane ranking experiment."""
import unittest
from experiments.chat_fusion import WEIGHTS, ablate, fuse, signals, diagnose


class Fusion(unittest.TestCase):
    def test_omit_one_lane_only(self):
        rows = {name:[i] for i, name in enumerate(WEIGHTS)}
        table = ablate(rows)
        self.assertEqual(table["two"], [0, 1])
        self.assertEqual(len(table["six"]), 6)
        for i, name in enumerate(WEIGHTS):
            self.assertEqual(set(table["no_"+name]), set(range(6))-{i})

    def test_cap_and_tie(self):
        self.assertEqual(fuse({"a":list(range(41)), "b":[3]}, {"a":1, "b":1})[:2], [3,0])
        self.assertEqual(fuse({"a":list(range(41))}, {"a":1}), list(range(30)))

    def test_links_and_locality(self):
        hist = [(1,"a","供应商 发货"),(2,"a","同意"),(3,"b","供应商 运单"),
                (4,"c","运单 发货"),(5,"d","其它")]
        q = "供应商"
        tagged = {s:[(w, "n") for w in s.split()] for _,_,s in hist}
        tagged[q] = [(q,"n")]
        probes = {}
        lanes = signals(hist,q,tagged,[0],[2],probes=probes)
        self.assertEqual(len(probes), 6)
        self.assertIn(1, probes["only_adjacent"])
        self.assertIn(1, probes["only_speaker"])
        self.assertNotIn(1, probes["only_term"])
        self.assertEqual(len(diagnose(lanes,probes)), 8)
        self.assertEqual(set(lanes["entity"]),{0,2})
        self.assertEqual(set(lanes["label"]),{0,2})
        self.assertIn(3,lanes["community"])
        self.assertIn(1,lanes["graph"])
        self.assertEqual(lanes, signals(hist,q,tagged,[0],[2]))
        for lane in lanes.values():
            self.assertTrue(set(lane)<=set(range(5)))
        for bad in [[-1], [5], [0,0]]:
            with self.assertRaises(ValueError):
                signals(hist,q,tagged,bad,[1])

    def test_empty_no_votes(self):
        self.assertEqual(ablate(signals([], "test", {"test":[]}, [], []))["six"], [])


if __name__=="__main__":
    unittest.main()
