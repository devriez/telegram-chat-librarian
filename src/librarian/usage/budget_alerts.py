"""One log warning per threshold and configured budget, shared by workers."""


def warn(db, provider, counted, limit):
    if limit <= 0 or counted * 100 < limit * 80:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS budget_alerts (
        provider TEXT, cap INTEGER, threshold INTEGER, PRIMARY KEY(provider, cap, threshold))""")
    for threshold in (80, 95):
        if counted * 100 >= limit * threshold:
            added = db.execute(
                "INSERT OR IGNORE INTO budget_alerts VALUES (?,?,?)", (provider, limit, threshold)
            )
            if added.rowcount:
                print(
                    f"WARNING {provider} ≥ {threshold}% of local budget including reserves",
                    flush=True,
                )
