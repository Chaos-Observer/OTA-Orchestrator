"""Own only resources allocated by the current scenario invocation."""
import atexit
from contextlib import contextmanager, ExitStack
from contextvars import ContextVar
import shutil
import tempfile

_stack = ContextVar("scenario_stack", default=None)


@contextmanager
def isolated():
    with ExitStack() as stack:
        token = _stack.set(stack)
        try:
            yield
        finally:
            _stack.reset(token)


def directory(prefix):
    stack = _stack.get()
    if stack is None:
        path = tempfile.mkdtemp(prefix=prefix)
        atexit.register(shutil.rmtree, path, True)
        return path
    return stack.enter_context(tempfile.TemporaryDirectory(prefix=prefix))


def manage(fw):
    stack = _stack.get()
    if stack is not None:
        stack.callback(fw.close)
    return stack is not None
