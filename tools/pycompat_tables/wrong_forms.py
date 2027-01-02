"""wrong_forms: the requests of the recorder's wrong forms (tools/recorder/over_http.py), each of which has its answer in
tests/fixtures/recorded/http/scenes/ground. Fields are separated by tabs:

  label  method  path  body

`path` is as it was sent, its query with it; `body` a JSON string, or - where there is none. Every body was sent as
application/json."""
import json, os, sys

CRATE = "server"
GZIP = True   # some bodies are a list or a text one past its limit

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROFILE = 1   # the profile's id on the recorder's install


def lines():
    from . import _app
    return _app.asked(__file__)


def made():
    sys.path[:0] = [ROOT, os.path.join(ROOT, "tools"), os.path.join(ROOT, "tools", "recorder")]
    import over_http
    from server import main

    for step in over_http.form_steps(main.app, PROFILE):
        send = step["send"]
        body = send["text"] if "text" in send else json.dumps(send["json"]) if "json" in send else None
        yield [step["label"], send["method"], send["path"], "-" if body is None else json.dumps(body)]


if __name__ == "__main__":
    for fields in made():
        print("\t".join(fields))
