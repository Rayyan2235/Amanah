def visitor_address(forwarded_for: str | None, peer: str | None, hops: int) -> str:
    """The entry `hops` places from the right of X-Forwarded-For: only trusted proxies write
    there. Entries further left come from the client and are ignored."""
    entries = [entry.strip() for entry in (forwarded_for or "").split(",") if entry.strip()]
    if hops >= 1 and len(entries) >= hops:
        return entries[-hops]
    return peer or ""
