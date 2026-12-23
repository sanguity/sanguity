"""Run the API:  python -m server   (HOST and PORT from the environment; defaults 0.0.0.0:8000).

First the settings that need a restart (#1121, server_settings.py): the values changed on the page are tried, and kept
once the server has run healthy with them, else the next start falls back to the last good ones. That's decided before
anything reads a setting (security.py reads HASH_PARALLEL as it's imported), so the app is imported after.

(#1159) With built-in HTTPS set (a certificate and key in the data folder), the same app is also served over HTTPS on
HTTPS_PORT, pages included, by a second uvicorn server in a thread of its own (the first runs the app's start-up and
handles the signals); healthy then means both are serving, and, with an outbound proxy set, that it answers. (#1576)
It's started once the first reports started, its start-up done (schema upgrade, key and pepper, re-encryption), as
nothing reaches the app behind nginx before then.

(#1339) With a sharing port set (SHARING_PORT, and its address), a third uvicorn server serves sharing.sharing_app(app)
on it, in a thread of its own once the first has started, as built-in HTTPS's; healthy then needs it serving too."""
import logging
import threading
import time

import h11
import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from . import https_guard, server_settings

HEAD_SECONDS = 60   # (#1519) nginx's client_header_timeout (its default, as nginx.conf leaves it)
BODY_SECONDS = 60   # (#1640) nginx's client_body_timeout (its default): the most between two parts of a request body
# (request body limits) the most a whole request body may take: BODY_LEAST_SECONDS, and a second more for each BODY_RATE
# bytes of it (its Content-Length, at most its route's cap, https_guard.rule; without a length, the cap). At 16 KB a
# second, the receiver's own floor for a body (watch/receiver.py's PREAUTH_RATE), the largest body, a 4 GB upload
# (nginx.conf's 4g, UPLOAD_MAX_FILE_MB's 4,096 at most), has about 73 hours, a 25 MB photo about 28 minutes, and a
# body of 64 KB or less (every other API route's) about a minute
BODY_LEAST_SECONDS = 60
BODY_RATE = 16 * 1024   # bytes a second: 128 kbit/s
LINGER_SECONDS = 30   # nginx's lingering_time: once a request is answered, the most the rest of its body is waited for
SEND_SECONDS = 60   # (request body limits) nginx's send_timeout (its default): the most an answer waits with none taken
MOST_CONNECTIONS = 1024   # a documented cap: docker/nginx-main.conf's worker_connections, which nginx allows per worker


class HeadInTime(H11Protocol):
    """(#1519) A connection whose request head hasn't all arrived within HEAD_SECONDS is closed: a new connection's
    first, or the next on a kept-alive one (uvicorn's keep-alive timeout stops at its first byte), as nginx does.
    Timed while h11 waits for a head (IDLE), stopped once one has arrived; the TLS handshake before it is asyncio's
    (60 s). (#1640) Then its body: closed when nothing of it arrives for BODY_SECONDS while h11 waits for it
    (SEND_BODY), each part restarting the wait, as nginx's client_body_timeout, but not while the wait is ours (reading
    paused for the app to catch up, or a 100 Continue it hasn't asked for yet). (request body limits) And the whole
    body in its time (body_seconds), however its parts arrive: past it the connection is closed without an answer.
    Once the request is answered, the rest of its body is waited for LINGER_SECONDS at most, as nginx's lingering
    close. (request body limits) Sending its answer gets a time of its own, as nginx's send_timeout: while what's
    written waits for the client (writing paused), or while the connection closes with some of it unsent,
    SEND_SECONDS in which it takes none of it closes the connection at once; each time it takes some, timed again.
    And a connection past MOST_CONNECTIONS is closed as it's made, without an answer, as nginx past its
    worker_connections."""
    def __init__(self, config, *a, **kw):
        super().__init__(config, *a, **kw)
        if config.ws == "none":   # the sharing port's (sharing_server): it logs to a logger of its own, which answers only
            # errors, so what the internet sends there (an upgrade, a request that doesn't parse) is refused without a line
            self.logger = logging.getLogger(SHARING_LOG)

    head_timer = None
    body_timer = None
    body_deadline = None
    send_timer = None
    send_mark = None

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
        if state is h11.SEND_BODY:   # from its head on, never restarted by a part (a closing connection's too)
            if self.body_deadline is None:
                self.body_deadline = self.loop.call_later(self.body_seconds(), self.body_past_deadline)
        else:
            self.stop("body_deadline")

    def body_seconds(self):
        """The most this request's whole body may take: BODY_LEAST_SECONDS and a second for each BODY_RATE bytes its
        Content-Length says, at most its route's cap (https_guard.rule), or the cap's without a length."""
        most = https_guard.rule(self.scope["path"])[1]
        length = dict(self.headers).get(b"content-length", b"")
        if length.isdigit():
            most = min(most, int(length))
        return BODY_LEAST_SECONDS + most / BODY_RATE

    def on_response_complete(self):
        super().on_response_complete()
        self.time_closing()
        if self.conn.their_state is h11.SEND_BODY and self.body_deadline is not None:   # answered before its body came
            when = min(self.body_deadline.when(), self.loop.time() + LINGER_SECONDS)
            self.body_deadline.cancel()
            self.body_deadline = self.loop.call_at(when, self.body_past_deadline)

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

    def body_past_deadline(self):
        self.body_deadline = None
        if self.conn.their_state is h11.SEND_BODY:   # still arriving: closed at once, whoever is waiting on whom
            self.transport.abort()

    def pause_writing(self):   # what's written waits for the client to take it
        super().pause_writing()
        if self.send_timer is None:
            self.time_sending()

    def resume_writing(self):
        self.stop("send_timer")
        super().resume_writing()
        self.time_closing()   # the client took some: the rest, while it closes, timed again

    def timeout_keep_alive_handler(self):
        super().timeout_keep_alive_handler()
        self.time_closing()

    def time_closing(self):
        """A closing connection with some of its answer unsent and its sending not timed (too little of it to pause
        writing, or writing resumed): timed as sending, until it's all taken or the time runs out."""
        if self.send_timer is None and self.transport.is_closing() and self.unsent() != (0, 0):
            self.time_sending()

    def time_sending(self):
        self.send_mark = self.unsent()
        self.send_timer = self.loop.call_later(SEND_SECONDS, self.send_too_slow)

    def unsent(self):
        """What waits to be sent, at each layer: this transport's, and under TLS the connection's own beneath it
        (asyncio's SSL transport hands it on only once that one has room), so any of it the client takes shows."""
        under = getattr(getattr(self.transport, "_ssl_protocol", None), "_transport", None)
        return self.transport.get_write_buffer_size(), under.get_write_buffer_size() if under is not None else 0

    def send_too_slow(self):
        self.send_timer = None
        if not (self.flow.write_paused or self.transport.is_closing()):
            return
        if self.unsent() != self.send_mark:   # the client took some: timed again
            self.time_sending()
        else:
            self.transport.abort()

    def connection_lost(self, exc):
        self.stop("head_timer")
        self.stop("body_timer")
        self.stop("body_deadline")
        self.stop("send_timer")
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
    nginx's limits: nginx.conf's (https_guard), (#1519) a request head in time, (#1640) each part of its body and
    (request body limits) the whole of it, its answer sent on in time, and a cap on connections, past which one is
    closed as it's made (HeadInTime). uvicorn's limit_concurrency is one more, so its own plain 503 (which doesn't pass through the app or
    https_guard, so it carries none of their headers) is left only for requests still running after their connections
    closed."""
    return uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, ssl_certfile=files[0], ssl_keyfile=files[1],
                                         proxy_headers=False, server_header=False, access_log=False, lifespan="off",
                                         http=HeadInTime, limit_concurrency=MOST_CONNECTIONS + 1))


SHARING_LOG = "uvicorn.error.sharing"


def plain_server(app, opts, demo):
    """The plain port's listener for app (main.app) and opts (server_settings.uvicorn_options). Behind nginx its limits
    are nginx's. Demo mode's visitors reach it with no nginx in front: there it has the same limits as built-in
    HTTPS's (the size of a body, the time to send a head and a body, a cap on connections), so a large or slow request
    holds nothing the app would answer with."""
    served = server_settings.asgi_app(https_guard.Limits(app) if demo else app, opts["forwarded_allow_ips"])
    return uvicorn.Server(uvicorn.Config(served, host=opts["host"], port=opts["port"], proxy_headers=False,
                                         server_header=False, access_log=False,
                                         **({"http": HeadInTime, "limit_concurrency": MOST_CONNECTIONS + 1} if demo else {})))


def sharing_server(app, port, files=None):
    """(#1339) The sharing port's listener, built as https_server is (no forwarded header believed by uvicorn: the
    app's sharing.Peer reads its trusted proxies'; a request head and body in time; a cap on connections), plain HTTP
    for a tunnel or proxy in front, or HTTPS with built-in HTTPS's certificate (files). No WebSocket: with ws "none"
    an upgrade is answered as a plain request, which Only refuses."""
    tls = {"ssl_certfile": files[0], "ssl_keyfile": files[1]} if files else {}
    server = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, proxy_headers=False, server_header=False,
                                         access_log=False, lifespan="off", http=HeadInTime, ws="none",
                                         limit_concurrency=MOST_CONNECTIONS + 1, **tls))
    # after the Config: its logging set-up (uvicorn's dictConfig) puts every logger under "uvicorn.error" back to its parent's level
    from . import main
    own = logging.getLogger(SHARING_LOG)   # an error on the sharing port is still logged, as quietly as any
    own.setLevel(logging.ERROR)
    if not any(isinstance(f, main.QuietTracebacks) for f in own.filters):
        own.addFilter(main.QuietTracebacks())
    return server


def sharing_listener(app):
    """(#1339) The sharing port's server for app (main.app), or None: off while SHARING_PORT is empty; not opened, and
    said in the log, without its address (its host check needs it) or, with Built-in certificate, without built-in
    HTTPS's certificate and key. The page refuses both before saving; the environment and a reset can still leave
    them so, and a start is never refused for them."""
    port = server_settings.value("SHARING_PORT")
    if port == "":
        return None
    from . import sharing
    if not server_settings.value("SHARING_ADDRESS"):
        sharing.log.warning(sharing.NOT_OPENED_ADDRESS)
        return None
    files = None
    if server_settings.value("SHARING_TLS") == "builtin" and (files := server_settings.https_files()) is None:
        sharing.log.warning(sharing.NOT_OPENED_CERT)
        return None
    sharing.log.info(sharing.OPENED, port, "HTTPS" if files else "HTTP")
    return sharing_server(sharing.sharing_app(app), port, files)


def running(server, *listeners):
    """(#1339) server started and not stopping, and each other listener (None: not opened) started."""
    return bool(server.started and not server.should_exit) and all(s is None or s.started for s in listeners)


def serve_once_started(server, listener, poll=0.1, sharing=False):
    """(#1576) listener run in a thread of its own once server has started (its lifespan's start-up done and
    listening); never if server stops first. The thread is "https", or (#1339) "sharing" for the sharing port's
    (diagnostic.THREAD_NAMES names each)."""
    def run():
        while not (server.started or server.should_exit):
            time.sleep(poll)
        if not server.should_exit:
            listener.run()
    if sharing:
        t = threading.Thread(target=run, name="sharing", daemon=True)
    else:
        t = threading.Thread(target=run, name="https", daemon=True)
    t.start()
    return t


def refuse_phone_mode():
    """Phone mode has no sign-in and is for the phone app's own process: never a server. Before anything is read or
    written."""
    import sys
    from . import config
    if config.PHONE:
        from . import phone
        sys.exit(phone.SERVER_SAID)


if __name__ == "__main__":
    refuse_phone_mode()
    refuse_newer_database()
    server_settings.start()
    opts = server_settings.uvicorn_options()
    from . import config, main, net
    main.set_log_level()
    # whose X-Forwarded-For/-Proto to believe (FORWARDED_ALLOW_IPS: the page's setting; the environment's was copied into it once, on first start): only
    # a proxy on this machine unless told otherwise (every template sets "*": there only nginx can reach the app, and it
    # overwrites the header). uvicorn's own middleware, as proxy_headers=True adds it, with each request's peer kept
    server = plain_server(main.app, opts, config.DEMO)
    https = None
    if (files := server_settings.https_files()):
        https = https_server(https_guard.https_app(main.app), files, server_settings.value("HTTPS_PORT"))
        serve_once_started(server, https)
    if (shared := sharing_listener(main.app)) is not None:   # (#1339) the sharing port, once the start-up is done
        serve_once_started(server, shared, sharing=True)
    proxy_seen = []   # the outbound proxy answered once, as these settings are tried (net.proxy_answers)

    def healthy():
        if not running(server, https, shared):
            return False
        if server_settings.value("OUTBOUND_PROXY") and not proxy_seen:
            if not net.proxy_answers():
                return False
            proxy_seen.append(True)
        return True
    # healthy, for new values to be kept: listening with the app's start-up done, and not stopping (asked in-process)
    server_settings.watch(healthy)
    server.run()
