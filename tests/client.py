"""TestClient's calls, answered by a server that is a program of its own (tests/serving.py) instead of the app in this
process. What is sent is what TestClient sends, since it is TestClient that makes each request: only the last step, to
the app, goes over a connection to 127.0.0.1 instead. Fictional data only.

  c = Client(served)          served: serving.serve()'s, or a server's address (http://127.0.0.1:8000)
  c.get("/api/me")            get post put patch delete request stream, .cookies, .headers, as TestClient's

Three things are not as they are in one process. An error in the server arrives as its answer, a 500: as TestClient raises
such an error, any 500 raises here (ServerError) unless raise_server_exceptions is False, or ANSWERS_500 is set for a test
that expects an answer of 500 the app gives on purpose. The address a request comes from is this machine's, so `client`
can't be given. And a program answers plain HTTP: with an https base_url, X-Forwarded-Proto says so, as the nginx in front
of it would (it believes this machine, by default). A server that says nothing for TIMEOUT seconds is not waited for.

swap() puts it in TestClient's place for a test file imported after it, whose tests are left as they are
(tests/serving_methods.py --run): TestClient(main.app) is then a Client of the program started on this process's data
folder, entered and left as the app's own start and stop; for any other app it is TestClient still."""
import sys

import fastapi.testclient
import starlette.testclient
from fastapi.testclient import TestClient
from starlette.testclient import httpx


TIMEOUT = 120
ANSWERS_500 = False


class ServerError(AssertionError):
    """The server answered 500."""


async def _no_app(scope, receive, send):
    raise AssertionError("a Client's requests go to its program")


class _ToProgram(httpx.BaseTransport):
    def __init__(self, base, raises=True):
        self.raises = raises
        self.base = base   # a function: a program started again may have moved
        # a connection of its own for each request: none kept open for a server that stops in between
        self.http = httpx.HTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))

    def handle_request(self, request):
        to = httpx.URL(self.base())
        headers = request.headers.copy()
        if request.url.scheme == "https":
            headers.setdefault("X-Forwarded-Proto", "https")
        sent = httpx.Request(request.method, request.url.copy_with(scheme=to.scheme, host=to.host, port=to.port),
                             headers=headers, stream=request.stream,   # (Host is among its headers already)
                             extensions={"timeout": dict.fromkeys(("connect", "read", "write", "pool"), TIMEOUT)})
        got = self.http.handle_request(sent)
        if got.status_code == 500 and self.raises and not ANSWERS_500:
            said = got.read()[:500]
            got.close()
            raise ServerError(f"{request.method} {request.url.path}: the server answered 500 ({said!r}); its log says why")
        return got

    def close(self):
        self.http.close()


class Client(TestClient):
    def __init__(self, served, base_url="http://testserver", *, cookies=None, headers=None, follow_redirects=True,
                 raise_server_exceptions=True):
        super().__init__(_no_app, base_url=base_url, cookies=cookies, headers=headers, follow_redirects=follow_redirects)
        self._transport = _ToProgram((lambda: served) if isinstance(served, str) else (lambda: served.base), raise_server_exceptions)

    def __enter__(self):   # the program's start-up is its own
        return self

    def __exit__(self, *a):
        self.close()


# ---------------------------------------------------------------- in TestClient's place

class _Running:
    """The program the swapped clients share: started as the first of them is entered (or, never entered, first asks),
    stopped as the last one entered is left."""
    def __init__(self):
        self.served, self.entered = None, 0

    def start(self):
        from server import atrest, config, db as dbm, jobs
        from tests import serving
        self.stop()
        self.served = serving.serve(config.DATA_DIR)
        serving.stand_in(self.served)
        db = dbm.connect()
        try:   # the app's start-up in this process would have left it the key and the pepper: the tests' own library calls need them
            atrest.check_key(db)
            atrest.load_pepper(db)
        finally:
            db.close()
        jobs.start()   # for what is asked of the app here (HERE), or given to it by the tests' own calls

    def stop(self):
        if self.served is not None:
            from server import jobs
            jobs.stop()
            self.served.stop()
            self.served = None

    @property
    def base(self):
        if self.served is None:
            self.start()
        return self.served.base


_running = _Running()


class _Either(httpx.BaseTransport):
    """To the program, or to the app in this process while HERE is set."""
    def __init__(self, program, here):
        self.program, self.here = program, here

    def handle_request(self, request):
        return (self.here if HERE else self.program).handle_request(request)

    def close(self):
        self.program.close()


HERE = False   # a test that isn't on the list asks the app here, on the same data folder: its patches are of this process


class _AppClient(Client):
    def __init__(self, app, *a, raise_server_exceptions=True, **kw):
        super().__init__(_running, *a, raise_server_exceptions=raise_server_exceptions, **kw)
        self._here = TestClient(app, raise_server_exceptions=raise_server_exceptions)
        self._transport = _Either(self._transport, self._here._transport)

    def __enter__(self):
        if _running.entered:   # the start-up again, beside the one that runs
            _running.served.restart()
        else:
            _running.start()
        _running.entered += 1
        return self

    def __exit__(self, *a):
        _running.entered -= 1
        if not _running.entered:
            _running.stop()


def swap():
    from tests import serving
    serving.read_databases_apart()   # before the test file is read: closing a database file here would drop its locks
    def client(app, *a, **kw):
        main = sys.modules.get("server.main")
        return _AppClient(app, *a, **kw) if main is not None and app is main.app else TestClient(app, *a, **kw)
    fastapi.testclient.TestClient = starlette.testclient.TestClient = client
