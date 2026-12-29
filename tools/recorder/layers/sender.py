"""What became of notifications after their rows were made, as the case noted it while it ran (cases/sender.py):
steps, each {"step", "at", "given" (what the sending function's stand-in was given, and what it answered), "returned"
(run_queued's count, or the rows due_doses or due_refills made), "rows" (notify_sent afterwards), "optins" (how many
each person has), "activity" (new notify.fail entries)}, with "stopped" where the sender died mid-send and "second"
where another look ran during a send (the rows as it found them, and its count); and, in the case of a line the records
ended, "days". None for every other case."""

NAME = "sender"


def record(run):
    return getattr(run, "sender", None)
