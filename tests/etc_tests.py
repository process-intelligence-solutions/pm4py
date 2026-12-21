import os
import unittest

from pm4py.algo.discovery.inductive import algorithm as inductive_miner
from pm4py.algo.evaluation.precision import algorithm as etc_alg
from pm4py.objects.log.importer.xes import importer as xes_importer
from pm4py.objects.log.obj import Event, EventLog, Trace
from pm4py.objects.petri_net.obj import Marking, PetriNet
from pm4py.objects.petri_net.utils import align_utils, petri_utils
from tests.constants import INPUT_DATA_DIR
from pm4py.objects.conversion.process_tree import converter as process_tree_converter


class ETCTest(unittest.TestCase):
    def test_etc1(self):
        # to avoid static method warnings in tests,
        # that by construction of the unittest package have to be expressed in such way
        self.dummy_variable = "dummy_value"
        log = xes_importer.apply(os.path.join(INPUT_DATA_DIR, "running-example.xes"))
        process_tree = inductive_miner.apply(log)
        net, marking, final_marking = process_tree_converter.apply(process_tree)
        precision = etc_alg.apply(log, net, marking, final_marking, variant=etc_alg.ETCONFORMANCE_TOKEN)
        del precision

    def test_precision_with_concurrent_invisible_transitions(self):
        net = PetriNet("concurrent invisible transitions")
        source, p1, p2, q1, q2, sink = (
            petri_utils.add_place(net, name)
            for name in ("source", "p1", "p2", "q1", "q2", "sink")
        )
        start = petri_utils.add_transition(net, "start", "start")
        tau1 = petri_utils.add_transition(net, "tau1")
        tau2 = petri_utils.add_transition(net, "tau2")
        a = petri_utils.add_transition(net, "a", "A")
        c = petri_utils.add_transition(net, "c", "C")
        for src, dst in (
            (source, start), (start, p1), (start, p2),
            (p1, tau1), (tau1, q1), (p2, tau2), (tau2, q2),
            (q1, a), (q2, a), (a, sink), (p1, c), (q2, c), (c, sink),
        ):
            petri_utils.add_arc_from_to(src, dst, net)

        enabled = align_utils.get_visible_transitions_eventually_enabled_by_marking(
            net, Marking({p1: 1, p2: 1})
        )
        self.assertEqual(enabled, {a, c})

        trace = Trace(
            [Event({"concept:name": "start"}), Event({"concept:name": "C"})]
        )
        log = EventLog([trace])
        initial_marking = Marking({source: 1})
        final_marking = Marking({sink: 1})
        for variant in (
            etc_alg.Variants.ALIGN_ETCONFORMANCE,
            etc_alg.Variants.ETCONFORMANCE_TOKEN,
        ):
            with self.subTest(variant=variant.name):
                precision = etc_alg.apply(
                    log, net, initial_marking, final_marking, variant=variant
                )
                self.assertAlmostEqual(precision, 2 / 3)


if __name__ == "__main__":
    unittest.main()
