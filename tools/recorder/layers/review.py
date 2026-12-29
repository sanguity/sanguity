"""The import's reviews, as the page gets them (jobs.get): what would be saved, its labs, units and duplicates; again
after a payments file's choice; and the job once it was saved. Where a case uploads more than once, "earlier"
first: the same two of each upload ahead of the last."""

NAME = "review"


def record(run):
    if run.job is None:
        return None
    last = {"reviews": run.before, "saved": run.job}
    return {"earlier": run.earlier, **last} if run.earlier else last
