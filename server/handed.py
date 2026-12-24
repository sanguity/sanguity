"""A person's file as whatever reads it is given it: a path, or a span of a file that's already open (Handed), for a
reader that can't open anything by its path (the phone app's). The importers open every file of an upload through here,
so they read both alike.

A path is opened as open() does, with open()'s errors. A span that can't be read raises Unreadable, which isn't an
OSError: an importer passes over some of those (a file it can't open isn't its kind), and a file the phone couldn't read
must stop the import, never shorten it.

Standard library only: build.py reads through the importers too."""
import errno, io, os


class Unreadable(Exception):
    """A read of a Handed failed, or its file ended before the span did."""

    def __init__(self, message="A file couldn't be read on this phone."):
        super().__init__(message)


class Handed:
    """size bytes from `at` of the open file fd, which stays its owner's to close; name: what the file is called."""

    def __init__(self, fd: int, at: int, size: int, name: str) -> None:
        self.fd, self.at, self.size, self.name = fd, at, size, name

    def open(self) -> io.BufferedReader:
        return io.BufferedReader(_Span(self))


class _Span(io.RawIOBase):
    """A Handed's bytes, with a position of its own (os.pread never moves the file's, which other readers share)."""

    def __init__(self, of):
        self.of, self.pos = of, 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=os.SEEK_SET):
        to = offset + {os.SEEK_SET: 0, os.SEEK_CUR: self.pos, os.SEEK_END: self.of.size}[whence]
        if to < 0:   # as a file says it: zipfile looks for a zip's end this way in one too short to have it
            raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))
        self.pos = to
        return to

    def tell(self):
        return self.pos

    def readinto(self, into):
        want = min(len(into), self.of.size - self.pos)
        if want <= 0:
            return 0
        try:
            got = os.pread(self.of.fd, want, self.of.at + self.pos)
        except (OSError, OverflowError) as e:
            raise Unreadable() from e
        if not got:   # the file is shorter than was said
            raise Unreadable()
        into[:len(got)] = got
        self.pos += len(got)
        return len(got)


def opened(file, mode="rb", encoding=None):
    """The file open to read: open(file, mode, encoding=encoding) of a path, a Handed's span ("rb" or "r")."""
    if not isinstance(file, Handed):
        return open(file, mode, encoding=encoding)
    if mode not in ("rb", "r") or mode == "rb" and encoding:
        raise ValueError(f"a handed file isn't opened as {mode!r}" + (f" with encoding {encoding!r}" if encoding else ""))
    return file.open() if mode == "rb" else io.TextIOWrapper(file.open(), encoding=encoding)


def size(file) -> int:
    return file.size if isinstance(file, Handed) else os.path.getsize(file)


def is_file(file) -> bool:
    return isinstance(file, Handed) or os.path.isfile(file)


def base(file) -> str:
    """The file's name without its folders."""
    return os.path.basename(file.name if isinstance(file, Handed) else file)
