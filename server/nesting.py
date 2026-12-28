"""How deep JSON from outside may nest, checked before anything parses it (importers/common.py, where the code is).

  loads(data, what)   json.loads for JSON that came from outside: TooDeep, a ValueError in words, past MAX_DEPTH
  check(text, what)   the same refusal alone, for a caller that parses the text itself
  too_deep(data)      whether a request's body is
  depth(text)         how many lists and objects lie inside each other"""
from .importers.common import (MAX_DEPTH, TooDeep, json_depth as depth, json_loads as loads, json_too_deep as too_deep,  # noqa: F401
                               refuse_too_deep as check)
