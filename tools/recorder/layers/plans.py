"""The plan years typed on Costs (costplan.plans) and each year's sums from the records' claims (costplan.years);
nothing where there is neither."""

NAME = "plans"


def record(run):
    from server import costplan, records
    plans = costplan.plans(run.db, run.pid)
    years = costplan.years(records.assemble(run.db, run.pid) or {}, plans)
    return {"plans": plans, "years": years} if plans or years else None
