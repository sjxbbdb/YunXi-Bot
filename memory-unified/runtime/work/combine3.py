"""Optional two-stage search. Never expand what the final judge may see."""
from match3 import propose, joint, verify_response
from recall3 import retrieve
from context import require, quoted_instruction
from association import eligible
import frames


def deep(view, text, features, *, recent=(), visible=(), bias=None, index=None,
         verify=None, judge=None, intent=None):
    q, ids = propose(view, text, features, recent=recent, visible=visible, bias=bias, index=index)
    trace = dict(degraded=False, route="deep", resolved=q != text, shortlist=ids[:])
    if not ids:
        return [], trace
    if verify:
        verify(ids)
    if all(k in features for k in view.by if view.ok(k)) and eligible(text) and not quoted_instruction(text):
        def understand(message):
            if verify:
                verify(ids)
            return (intent or (lambda msg: frames.request("intent", {"message": msg}, "query")))(message)

        semantic, gate = retrieve(view, text, features=features, semantic=understand,
                                  recent=recent, visible=visible, bias=bias, index=index)
        if gate.get("degraded"):
            return [], dict(trace, degraded=True, reason=gate.get("reason", "intent_unavailable"))
        trace["prefilter"] = gate.get("path", "local")
        if semantic:
            v = semantic[0]
            candidate = view.by[v]["text"]
            if (v not in ids and v not in visible and view.ok(v) and not quoted_instruction(candidate)
                    and len(candidate.encode()) <= 490 and candidate not in q):
                # Preserve both local leaders. A second path may only compete for the third slot.
                ids = ids[:2] + [v]
                trace["expanded"] = True
    elif not all(k in features for k in view.by if view.ok(k)):
        return [], dict(trace, degraded=True, reason="incomplete_index")
    trace["shortlist"] = ids
    require(0 < len(ids) <= 3 and all(view.ok(v) and v not in visible for v in ids), "bad candidate")
    if verify:
        verify(ids)
    try:
        texts = [view.by[v]["text"] for v in ids]
        response = judge(q, texts) if judge else joint(q, texts, lambda: verify(ids) if verify else None)
        num = verify_response(response, q, [view.by[v]["text"] for v in ids])
    except (RuntimeError, ValueError, TypeError, OSError):
        return [], dict(trace, degraded=True, reason="relation_unavailable")
    if verify:
        verify(ids)
    return ([ids[num-1]] if num else []), dict(trace, relation=response["relation"], use=response["use"])
