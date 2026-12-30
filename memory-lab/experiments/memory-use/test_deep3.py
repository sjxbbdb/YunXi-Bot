import unittest
from unittest.mock import patch
from combine3 import deep
from context import View, Stale


class DeepSearch(unittest.TestCase):
    def setUp(self):
        self.v = View([dict(version=str(i), text="我平时去秋叶港习惯带上物件"+str(i), explicit=True,
                            ambient=i<5) for i in range(1,6)])
        self.features = {str(i):{} for i in range(1,5)}
        self.q = "路过秋叶港，我得想想出门时漏带什么了。"

    def test_third_slot_only_and_recheck_after_judge(self):
        verify=[]
        def judge(q,texts):
            self.assertEqual(texts,[self.v.by[x]["text"] for x in "124"])
            return {"choice":3,"relation":"shared_detail","use":"recurring_scene","current":"秋叶港","prior":"秋叶港"}
        with patch("combine3.propose", return_value=(self.q,list("123"))), patch(
                "combine3.retrieve", return_value=(["4"],{"path":"semantic"})):
            ids, trace = deep(self.v,self.q,self.features,verify=lambda x:verify.append(x[:]),judge=judge)
        self.assertEqual(ids,["4"])
        self.assertEqual(verify,[list("123"),list("124"),list("124")])
        self.assertTrue(trace["expanded"])

    def test_revoked_or_already_used_semantic_candidate_never_leaves(self):
        for k in ["4","5"]:
            with patch("combine3.propose", return_value=(self.q,list("123"))), patch(
                    "combine3.retrieve",return_value=([k],{})):
                def judge(q,texts):
                    self.assertEqual(texts,[self.v.by[x]["text"] for x in "123"])
                    return {"choice":0,"relation":"none","use":"insufficient","current":"","prior":""}
                self.assertFalse(deep(self.v,self.q,self.features,visible={"4"},judge=judge)[0])

    def test_partial_index_and_intent_error_cannot_elevate_local_hit(self):
        with patch("combine3.propose",return_value=(self.q,list("123"))):
            for features in ({},self.features):
                with patch("combine3.retrieve",return_value=([],{"degraded":True,"reason":"intent_unavailable"})):
                    got,trace=deep(self.v,self.q,features,judge=lambda *_:self.fail())
                self.assertFalse(got)
                self.assertTrue(trace["degraded"])

    def test_concurrent_revocation_prevents_second_request(self):
        calls=[]
        def check(ids):
            calls.append(tuple(ids))
            if len(calls)>1:raise Stale("changed")
        with patch("combine3.propose", return_value=(self.q,list("123"))), patch(
                "combine3.retrieve", return_value=(["4"],{"path":"semantic"})):
            self.assertRaises(Stale,deep,self.v,self.q,self.features,verify=check,judge=lambda *_:self.fail())
