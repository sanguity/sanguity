"""Run the API:  python -m server   (HOST and PORT from the environment; defaults 0.0.0.0:8000).

First the settings that need a restart (#1121, server_settings.py): the values changed on the page are tried, and kept
once the server has run healthy with them, else the next start falls back to the last good ones. That's decided before
anything reads a setting (security.py reads HASH_PARALLEL as it's imported), so the app is imported after.

(#1159) With built-in HTTPS set (a certificate and key in the data folder), the same app is also served over HTTPS on
HTTPS_PORT, pages included, by a second uvicorn server in a thread of its own (the first runs the app's start-up and
handles the signals); healthy then means both are serving, and, with an outbound proxy set, that it answers. (#1576)
It's started once the first reports started, its start-up done (schema upgrade, key and pepper, re-encryption), as
nothing reaches the app behind nginx before then."""
import threading
import time

import h11
import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from . import server_settings

HEAD_SECONDS = 60   # (#1519) nginx's client_header_timeout (its default, as nginx.conf leaves it)
BODY_SECONDS = 60   # (#1640) nginx's client_body_timeout (its default): the most between two parts of a request body
MOST_CONNECTIONS = 1024   # a documented cap: docker/nginx-main.conf's worker_connections, which nginx allows per worker


class HeadInTime(H11Protocol):
    """(#1519) A connection whose request head hasn't all arrived within HEAD_SECONDS is closed: a new connection's
    first, or the next on a kept-alive one (uvicorn's keep-alive timeout stops at its first byte), as nginx does.
    Timed while h11 waits for a head (IDLE), stopped once one has arrived; the TLS handshake before it is asyncio's
    (60 s). (#1640) Then its body: closed when nothing of it arrives for BODY_SECONDS while h11 waits for it
    (SEND_BODY), each part restarting the wait, as nginx's client_body_timeout, but not while the wait is ours (reading
    paused for the app to catch up, or a 100 Continue it hasn't asked for yet). And a connection past MOST_CONNECTIONS
    is closed as it's made, without an answer, as nginx past its worker_connections."""
    head_timer = None
    body_timer = None

    def connection_made(self, transport):
        super().connection_made(transport)
        if len(self.server_state.connections) > MOST_CONNECTIONS:
            self.transport.abort()   # connection_lost follows, taking it off the count
            return
        self.time_request()

    def data_received(self, data):
        self.stop("body_timer")   # each part of a body restarts its wait
        super().data_received(data)

    def handle_events(self):
        super().handle_events()
        self.time_request()

    def time_request(self):
        state, closing = self.conn.their_state, self.transport.is_closing()
        if state is h11.IDLE and not closing:
            if self.head_timer is None:
                self.head_timer = self.loop.call_later(HEAD_SECONDS, self.head_too_slow)
        else:
            self.stop("head_timer")
        if state is h11.SEND_BODY and not closing:
            if self.body_timer is None:
                self.body_timer = self.loop.call_later(BODY_SECONDS, self.body_too_slow)
        else:
            self.stop("body_timer")

    def stop(self, name):
        if (timer := getattr(self, name)) is not None:
            timer.cancel()
            setattr(self, name, None)

    def head_too_slow(self):
        self.head_timer = None
        if self.conn.their_state is h11.IDLE:
            self.transport.abort()   # at once: a TLS close would wait for the peer's close_notify

    def body_too_slow(self):
        self.body_timer = None
        if self.conn.their_state is not h11.SEND_BODY or self.transport.is_closing():
            return
        if self.flow.read_paused or (self.cycle is not None and self.cycle.waiting_for_100_continue):
            self.time_request()   # waiting on the app, not the client: timed again
        else:
            self.transport.abort()

    def connection_lost(self, exc):
        self.stop("head_timer")
        self.stop("body_timer")
        super().connection_lost(exc)


def refuse_newer_database():
    """A database a newer Sanguity migrated: say so in the words and stop before uvicorn starts (its start-up would print
    them inside a long traceback). Opened read-only, nothing written; the lifespan's check stays as a backstop."""
    import os
    import sqlite3
    import sys
    from . import config, db
    if not os.path.exists(config.DB_PATH):
        return
    try:
        con = sqlite3.connect(f"file:{config.DB_PATH}?mode=ro", uri=True, timeout=10)
        try:
            newer = con.execute("PRAGMA user_version").fetchone()[0] > len(db.SCHEMA)
        finally:
            con.close()
    except sqlite3.Error:
        return   # not readable as a database: the start-up says what's wrong
    if newer:
        sys.exit("This database was written by a newer Sanguity: update, or restore the backup made before updating.")


def https_server(app, files, port):
    """(#1159's review) The built-in HTTPS listener: reached by clients directly, so no forwarded header believed, and
    nginx's limits: nginx.conf's (https_guard), (#1519) a request head in time and (#1640) its body, and a cap on
    connections, past which one is closed as it's made (HeadInTime). uvicorn's limit_concurrency is one more, so its own
    plain 503 (which doesn't pass through the app or https_guard, so it carries none of their headers) is left only for
    requests still running after their connections closed."""
    return uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, ssl_certfile=files[0], ssl_keyfile=files[1],
                                         proxy_headers=False, server_header=False, access_log=False, lifespan="off",
                                         http=HeadInTime, limit_concurrency=MOST_CONNECTIONS + 1))


def serve_once_started(server, https, poll=0.1):
    """(#1576) https run in a thread of its own once server has started (its lifespan's start-up done and listening);
    never if server stops first."""
    def run():
        while not (server.started or server.should_exit):
            time.sleep(poll)
        if not server.should_exit:
            https.run()
    t = threading.Thread(target=run, name="https", daemon=True)
    t.start()
    return t


if __name__ == "__main__":
    refuse_newer_database()
    server_settings.start()
    opts = server_settings.uvicorn_options()
    from . import main, net
    main.set_log_level()
    # whose X-Forwarded-For/-Proto to believe (FORWARDED_ALLOW_IPS: the page's setting; the environment's was copied into it once, on first start): only
    # a proxy on this machine unless told otherwise (every template sets "*": there only nginx can reach the app, and it
    # overwrites the header). uvicorn's own middleware, as proxy_headers=True adds it, with each request's peer kept
    served = server_settings.asgi_app(main.app, opts["forwarded_allow_ips"])
    server = uvicorn.Server(uvicorn.Config(served, host=opts["host"], port=opts["port"], proxy_headers=False,
                                           server_header=False, access_log=False))
    https = None
    if (files := server_settings.https_files()):
        from . import https_guard
        https = https_server(https_guard.https_app(main.app), files, server_settings.value("HTTPS_PORT"))
        serve_once_started(server, https)
    proxy_seen = []   # the outbound proxy answered once, as these settings are tried (net.proxy_answers)

    def healthy():
        if not (server.started and not server.should_exit) or (https is not None and not https.started):
            return False
        if server_settings.value("OUTBOUND_PROXY") and not proxy_seen:
            if not net.proxy_answers():
                return False
            proxy_seen.append(True)
        return True
    # healthy, for new values to be kept: listening with the app's start-up done, and not stopping (asked in-process)
    server_settings.watch(healthy)
    server.run()
