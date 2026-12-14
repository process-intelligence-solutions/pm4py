import importlib.util

from pm4py.util import constants as pm4_constants

if pm4_constants.ENABLE_INTERNAL_IMPORTS:
    from pm4py.algo import (
        analysis,
        clustering,
        comparison,
        conformance,
        connectors,
        discovery,
        evaluation,
        filtering,
        label_splitting,
        merging,
        organizational_mining,
        querying,
        simulation,
        transformation,
    )

    if importlib.util.find_spec("scipy"):
        from pm4py.algo import concept_drift
