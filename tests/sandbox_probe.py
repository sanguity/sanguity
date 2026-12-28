"""A function for tests to run in server.sandbox's child process: what the child's environment holds."""
import os


def environment(send):
    return dict(os.environ)
