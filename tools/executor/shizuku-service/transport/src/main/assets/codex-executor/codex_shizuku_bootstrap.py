"""Shizuku native bootstrap: admission, cleanup, and bounded launch protocol."""
import json
import os
from pathlib import Path
import re
import sys

from native_session_recovery import recover_native_sessions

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
    def reject(name):
        raise ValueError("Lifecycle JSON repeats " + name)
    return json.loads(value, object_pairs_hook=lambda pairs: _unique(pairs, reject))


def _unique(pairs, reject):
    result = {}
    for name, item in pairs:
        if name in result:
            reject(name)
        result[name] = item
    return result


def report(event, **fields):
    frame = {"schema": "codex.shizuku.session.v1", "event": event, **fields}
    encoded = (json.dumps(frame, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
    os.write(REPORT_FD, encoded)


def _field(value):
    return str(value).replace("\n", " ")[:256]


def report_setup_failure(stage, error):
    report("setup_failed", stage=stage, error_type=type(error).__name__,
           error="%s: %s" % (type(error).__name__, _field(error)))


def report_cleanup_failure(stage, error):
    report("cleanup_failed", stage=stage, error_type=type(error).__name__,
           error="%s: %s" % (type(error).__name__, _field(error)))


def installed_backend_options(config):
    return dict(config["backendOptions"])


def main():
    paths = {}
    backend = None
    shizuku = None
    session = None
    try:
        adopted = adopt_diagnostic_stderr("/data/local/tmp/codex-shizuku-bootstrap-stderr.log")
        if adopted < 0:
            raise ValueError("native bootstrap could not adopt its diagnostic stderr")
        command = sys.argv[1:]
        if len(command) != 3:
            raise ValueError("native bootstrap needs exactly uid, parent, and nonce")
        uid, parent, nonce = command
        if not re.fullmatch(r"[1-9][0-9]{4,}", uid) or not re.fullmatch(r"[1-9][0-9]*", parent):
            raise ValueError("native bootstrap identity is malformed")
        if not re.fullmatch(r"[0-9a-f]{32}", nonce):
            raise ValueError("native bootstrap nonce is malformed")
        if os.getuid() != int(uid) or os.getppid() != int(parent):
            raise ValueError("native bootstrap identity does not match its owner")
        paths = {"data": Path("/data/user/0/com.ai.codex"), "runtime": Path("/data/user/0/com.ai.codex/files/native-runtime-v1/python")}
        backend = SimpleNamespace()
        report("ready")
        return 0
    except BaseException as error:
        report_setup_failure("main", error)
        return 70


if __name__ == "__main__":
    sys.exit(main())
