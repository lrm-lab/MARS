"""Offline ablations over the local six-signal scorer."""
from ledger.fusion import WEIGHTS, fuse, signals


def ablate(lanes):
    """Removal is at score level, not removal of a shared feature index."""
    plans = {"two": ("vector","bm"), "six": tuple(WEIGHTS)}
    for key in WEIGHTS:
        plans["no_"+key] = tuple(k for k in WEIGHTS if k != key)
    return {name:fuse(lanes, {k:WEIGHTS[k] for k in keys}) for name,keys in plans.items()}


def diagnose(lanes, probes):
    """Post-hoc controls. Keep the graph vote weight and replace its edge set."""
    result = {k:fuse({**lanes,"graph":v}, WEIGHTS) for k,v in probes.items()}
    for name, group in (("trio", ("vector","bm","graph")),
                        ("fast", ("vector","bm","entity"))):
        result[name] = fuse(lanes, {k:WEIGHTS[k] for k in group})
    return result
