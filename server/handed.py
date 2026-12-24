"""A person's file, as a path or as a span of a file that's already open: the names the server uses for it. Nothing is
defined here: it's all importers/common.py's, where build.py, which loads no other part of the server, has it too."""
from .importers.common import Handed, Unreadable, file_name as base, file_size as size, is_file, opened   # noqa: F401
