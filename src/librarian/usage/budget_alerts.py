"""One log warning per threshold and configured budget, shared by workers."""

VOYAGE_THRESHOLDS = (80, 95, 100)


def voyage_total(db) -> int:
    """Include historical charges and dashboard adjustments, never provisional holds."""
    return db.execute(
        "SELECT coalesce(sum(tokens),0) FROM requests WHERE state IN ('confirmed','legacy')"
    ).fetchone()[0]


def warn(db, provider, counted, limit):
    if limit <= 0 or counted * 100 < limit * 80:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS budget_alerts (
        provider TEXT, cap INTEGER, threshold INTEGER, PRIMARY KEY(provider, cap, threshold))""")
    thresholds = VOYAGE_THRESHOLDS if provider == "Voyage" else (80, 95)
    for threshold in thresholds:
        if counted * 100 >= limit * threshold:
            added = db.execute(
                "INSERT OR IGNORE INTO budget_alerts VALUES (?,?,?)", (provider, limit, threshold)
            )
            if added.rowcount:
                print(
                    f"WARNING {provider} ≥ {threshold}% of local budget",
                    flush=True,
                )
