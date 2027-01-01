import random
import unittest
from collections import Counter

import pm4py


class DfgTests(unittest.TestCase):
    def test_filter_act_percentage(self):
        from pm4py.algo.filtering.dfg import dfg_filtering
        log = pm4py.read_xes("input_data/running-example.xes")
        dfg, sa, ea = pm4py.discover_dfg(log)
        act_count = pm4py.get_event_attribute_values(log, "concept:name")
        dfg_filtering.filter_dfg_on_activities_percentage(dfg, sa, ea, act_count, 0.1)

    def test_filter_paths_percentage(self):
        from pm4py.algo.filtering.dfg import dfg_filtering
        log = pm4py.read_xes("input_data/running-example.xes")
        dfg, sa, ea = pm4py.discover_dfg(log)
        act_count = pm4py.get_event_attribute_values(log, "concept:name")
        dfg_filtering.filter_dfg_on_paths_percentage(dfg, sa, ea, act_count, 0.3)


    @staticmethod
    def _reference_discover_dfg_uvcl(log):
        # the implementation of pm4py.util.compression.util.discover_dfg_uvcl
        # before it was rewritten as a single pass (kept as the reference)
        from pm4py.objects.dfg.obj import DFG
        from pm4py.util.compression.util import get_alphabet
        dfg = DFG()
        [
            dfg.graph.update({(t[i], t[i + 1]): log[t]})
            for t in log
            for i in range(0, len(t) - 1)
            if len(t)
        ]
        for a in get_alphabet(log):
            for t in log:
                if len(t) > 0:
                    if t[0] == a:
                        dfg.start_activities.update({a: log[t]})
                    if t[len(t) - 1] == a:
                        dfg.end_activities.update({a: log[t]})
        return dfg

    def _assert_same_dfg(self, log):
        from pm4py.util.compression.util import discover_dfg_uvcl
        new = discover_dfg_uvcl(log)
        old = self._reference_discover_dfg_uvcl(log)
        # same counts and same insertion order (the inductive miner's cuts
        # iterate the graph, so the order must not change)
        for field in ("graph", "start_activities", "end_activities"):
            self.assertEqual(list(getattr(old, field).items()),
                             list(getattr(new, field).items()), field)

    def test_discover_dfg_uvcl_random_logs(self):
        rng = random.Random(0)
        for _ in range(500):
            alphabet = list("abcdefghij")[:rng.randint(1, 10)]
            log = Counter()
            for _ in range(rng.randint(0, 25)):
                # empty traces and repeated activities included
                trace = tuple(rng.choices(alphabet, k=rng.randint(0, 12)))
                log[trace] += rng.randint(1, 9)
            self._assert_same_dfg(log)

    def test_discover_dfg_uvcl_logs(self):
        from pm4py.util.compression import util as comut
        for path in ("input_data/running-example.xes",
                     "input_data/receipt.xes",
                     "input_data/reviewing.xes"):
            log = pm4py.read_xes(path)
            uvcl = comut.get_variants(comut.project_univariate(log))
            self._assert_same_dfg(uvcl)


if __name__ == "__main__":
    unittest.main()
