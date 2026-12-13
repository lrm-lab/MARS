import unittest
from experiments.evidence_pack import pack


class EvidencePack(unittest.TestCase):
    def test_fixed_budget_and_uncovered_facet(self):
        first = list(range(10))
        turns = list(range(11))
        docs = [["start"]]*10 + [["finish"]]
        query = {"start", "finish"}
        self.assertEqual(pack(first,turns,docs,query,facets=False,temporal=False),first)
        new = pack(first,turns,docs,query,temporal=False)
        self.assertEqual(new,first[:9]+[10])
        self.assertEqual(pack(first,turns,docs,{"start"},temporal=False),first)
        self.assertEqual(pack(first[:4],turns,docs,query),first[:4])

    def test_temporal_complement(self):
        turns = [40,41,42,43,44,0,1,2,3,4,5,6,7,8,9]
        first = list(range(5,15))
        result = pack(first,turns,[[]]*15,[],facets=False)
        self.assertEqual(result[:8],first[:8])
        self.assertEqual(len(set(result)),10)
        self.assertTrue(any(turns[i] >= 40 for i in result))
        with self.assertRaises(ValueError):
            pack([0,0],turns,[[]]*15,[])


class Guard(unittest.TestCase):
    def test_requires_strict_gain_and_represented_context(self):
        from experiments.evidence_pack import guarded
        from unittest.mock import patch
        first = list(range(10))
        turns = list(range(11))
        docs = [["start"]]*10 + [["finish"]]
        query = {"start","finish","deadline"}
        replacement = first[:9]+[10]
        with patch("experiments.evidence_pack.pack",return_value=replacement):
            self.assertEqual(guarded(first,turns,docs,query),replacement)
            self.assertEqual(guarded(first,turns,docs,{"start"}),first)
            docs[9] = ["deadline"]
            self.assertEqual(guarded(first,turns,docs,query),first)
            docs[9] = ["start"]
            turns[9] = 100
            self.assertEqual(guarded(first,turns,docs,query),first)
