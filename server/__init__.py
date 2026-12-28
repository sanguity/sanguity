"""Sanguity backend: accounts, profiles, roles, sessions, and per-profile data served through role checks."""
import threading

# Every thread's stack, the same on every system; set here since each way the app starts imports this package before it
# makes a thread (python -m server and its HTTPS and sharing listeners, server.manage, the phone receiver).
THREAD_STACK = 4 * 1024 ** 2
threading.stack_size(THREAD_STACK)
