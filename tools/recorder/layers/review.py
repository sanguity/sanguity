"""The import's reviews, as the page gets them (jobs.get): what would be saved, its labs, units and duplicates; again
after a payments file's choice; and the job once it was saved."""

NAME = "review"


def record(run):
    if run.job is None:
        return None
    return {"reviews": run.before, "saved": run.job}
