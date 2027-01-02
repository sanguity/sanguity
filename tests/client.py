"""TestClient's calls, answered by a server that is a program of its own (tests/serving.py) instead of the app in this
process. What is sent is what TestClient sends, since it is TestClient that makes each request: only the last step, to
the app, goes over a connection to 127.0.0.1 instead. Fictional data only.

  c = Client(served)          served: serving.serve()'s, or a server's address (http://127.0.0.1:8000)
  c.get("/api/me")            get post put patch delete request stream, .cookies, .headers, as TestClient's

Three things are not as they are in one process. An error in the server is its answer (500), never raised here. The address
a request comes from is this machine's, so `client` can't be given. And a program answers plain HTTP: with an https
base_url, X-Forwarded-Proto says so, as the nginx in front of it would (it believes this machine, by default)."""
from fastapi.testclient import TestClient
from starlette.testclient import httpx


async def _no_app(scope, receive, send):
    raise AssertionError("a Client's requests go to its program")


class _ToProgram(httpx.BaseTransport):
    def __init__(self, base):
        self.base = base   # a function: a program started again may have moved
        # a connection of its own for each request: none kept open for a server that stops in between
        self.http = httpx.HTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))

    def handle_request(self, request):
        to = httpx.URL(self.base())
        headers = request.headers.copy()
        if request.url.scheme == "https":
            headers.setdefault("X-Forwarded-Proto", "https")
        sent = httpx.Request(request.method, request.url.copy_with(scheme=to.scheme, host=to.host, port=to.port),
                             headers=headers, stream=request.stream)   # (Host is among its headers already; no time limit, as TestClient)
        return self.http.handle_request(sent)

    def close(self):
        self.http.close()


class Client(TestClient):
    def __init__(self, served, base_url="http://testserver", *, cookies=None, headers=None, follow_redirects=True):
        super().__init__(_no_app, base_url=base_url, cookies=cookies, headers=headers, follow_redirects=follow_redirects)
        self._transport = _ToProgram((lambda: served) if isinstance(served, str) else (lambda: served.base))

    def __enter__(self):   # the program's start-up is its own
        return self

    def __exit__(self, *a):
        self.close()
