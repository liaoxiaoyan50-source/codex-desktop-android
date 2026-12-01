"""Shizuku native bootstrap: admission, cleanup, and bounded launch protocol."""
import json
import os
import signal
import sys
from types import SimpleNamespace

# The private lifecycle channel is not fd 2. fd 2 belongs to the system, the
# installed engine, and every child process; anything they print would land in
# the frame parser. The native owner duplicates its dedicated report pipe here
# at startup and points fd 2 at a diagnostic log instead, so report() frames are
# the only bytes on this descriptor.
REPORT_FD = 2


def adopt_diagnostic_stderr(path, *, report_fd=None):
    """Move the lifecycle protocol off fd 2; give stderr back to diagnostics.

    Called once, before any runtime module is imported: the engine prints
    progress lines to stderr during loading, and those used to be parsed as
    protocol frames. The original fd 2 is copied to a close-on-exec descriptor
    that only report() writes to, then fd 2 is redirected to an append-only log
    in the application's private directory. If the log cannot be opened, fd 2
    falls back to /dev/null so a failure never turns into protocol traffic.
    """
    global REPORT_FD
    protocol = os.dup(2) if report_fd is None else report_fd
    os.set_inheritable(protocol, False)
    try:
        diagnostic = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_CLOEXEC, 0o600)
    except OSError:
        diagnostic = os.open(os.devnull, os.O_WRONLY | os.O_CLOEXEC)
    os.dup2(diagnostic, 2)
    if diagnostic != 2:
        os.close(diagnostic)
    REPORT_FD = protocol
    return protocol


def strict_json(value):
    return json.loads(value)


def report(event, **fields):
    frame = {"schema": "codex.shizuku.session.v1", "event": event, **fields}
    encoded = (json.dumps(frame, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    os.write(REPORT_FD, encoded)


def report_setup_failure(stage, error):
    report("setup_failed", stage=stage, error=type(error).__name__ + ": " + str(error)[:512])


def report_cleanup_failure(stage, error):
    report("cleanup_failed", stage=stage, error=type(error).__name__ + ": " + str(error)[:512])


def installed_backend_options(config):
    options = dict(config["backendOptions"])
    return options


def run_session():
    adopt_diagnostic_stderr("/data/local/tmp/codex-shizuku-bootstrap-stderr.log")
    report("ready")
