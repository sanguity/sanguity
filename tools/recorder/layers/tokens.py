"""What is kept of a share link's or calendar feed's token (security.token_hash), of fixed made-up ones: the tokens in
the rows are random, so their hashes there are only paired. Nothing where the profile has neither."""
NAME = "tokens"

# made up; the second has what a port could encode otherwise
TOKENS = ("made-up-token_0123456789-abcdefghijklmnopqrstuv", "made-up token \u00e9 \U0001f600")


def record(run):
    from server import security
    if not run.db.execute("SELECT 1 FROM share_links WHERE profile_id=? UNION SELECT 1 FROM calendar_feeds WHERE profile_id=?",
                          (run.pid, run.pid)).fetchone():
        return None
    return [{"token": token, "hash": security.token_hash(token)} for token in TOKENS]
