def dedupe(events):
    out = []
    for e in events:
        if e["id"] not in [o["id"] for o in out]:
            out.append(e)
    return out
