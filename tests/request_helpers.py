"""Shared steps for request tests."""

from prism.core import change_requests as cr

SAFE_REASON = "Checked with the data owner; it is safe to go on"


def decide_build_flags(settings, domain, req_id, who):
    """The engineer decides the agent's review points in Build (D168): keep each one, with a reason when it is high."""
    req = cr.get_request(settings, domain, req_id)
    for f in req["flags"]:
        if f.get("stage") == "build" and not f.get("resolved_by"):
            req = cr.resolve_flag(settings, domain, req_id, f["id"],
                                  SAFE_REASON if f["severity"] == "high" else "Kept as it is", who)
    return req


def accept_build(settings, domain, req_id, who, **kw):
    """Build -> Verify after deciding the agent's review points."""
    decide_build_flags(settings, domain, req_id, who)
    return cr.accept(settings, domain, req_id, who, **kw)
