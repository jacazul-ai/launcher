"""Drive worker agent sessions in tmux panes: the drone protocol.

An orchestrator spawns a worker on an initiative, sends it one order at a
time, and waits for exactly that order's answer. An order is a
transaction: the text must show on the pane, the Enter must submit it,
and the send returns a receipt. A wait needs that receipt, and an answer
is a task note signed by the worker's session with an entry no older
than the receipt, never text that the question already contains.
"""

import hashlib
import os
import re
import secrets
import shlex
import subprocess
import time
from datetime import UTC, datetime

REFUSED = 2
NOT_RECEIVED = 3
TIMED_OUT = 4
WINDOW_CLOSED = 5
PERMISSION = 6
IDLE = 7

# Variables of the orchestrator's own session that must not leak into a
# worker: the worker's launcher sets its own session, focus and signature.
SESSION_ENV = (
    "JACAZUL_ENV_INITIALIZED",
    "JACAZUL_SESSION_ID",
    "JACAZUL_SESSION_SHORT",
    "JACAZUL_TASK_SIGNATURE",
    "JACAZUL_RESPONSE_SIGNATURE",
    "JACAZUL_FOCUS_PLAN",
    "JACAZUL_FOCUS_TASK",
)

DEFAULT_PERMISSION = (
    r"Do you want to (proceed|make this edit|create|run)"
    r"|Allow (once|always)|\(y/n\)|\[y/N\]"
)

RECEIPT_FORMAT = "%Y%m%dT%H%M%SZ"

# Every order starts with this mark, the orchestrator's session and a
# nonce, so a worker can tell an agent's order from the operator's words.
ORDER_MARK = "D.O"


class DroneError(Exception):
    """A refused or failed drone step, with its exit code."""

    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def _seconds(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def _tmux(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["tmux", *args], capture_output=True, text=True, check=False
    )


def receipt_now() -> str:
    return datetime.now(UTC).strftime(RECEIPT_FORMAT)


def receipt_time(receipt: str) -> datetime:
    try:
        return datetime.strptime(receipt, RECEIPT_FORMAT).replace(tzinfo=UTC)
    except ValueError as err:
        raise DroneError(
            REFUSED,
            f"'{receipt}' is not a drone receipt.\n"
            "   ACTION: pass the receipt=... value that send or spawn "
            "printed.",
        ) from err


def pane_exists(target: str) -> bool:
    return _tmux("list-panes", "-t", target).returncode == 0


def require_pane(target: str):
    if not pane_exists(target):
        raise DroneError(
            REFUSED,
            f"No tmux pane '{target}'.\n"
            "   ACTION: run 'tmux list-windows -a' and pass "
            "session:window, or the target spawn printed.",
        )


def capture(target: str) -> str:
    return _tmux("capture-pane", "-p", "-t", target).stdout


def _snapshot(target: str) -> str:
    return hashlib.sha1(capture(target).encode()).hexdigest()


def _changed(target: str, before: str, secs: float) -> bool:
    deadline = time.monotonic() + secs
    while time.monotonic() < deadline:
        time.sleep(min(0.25, secs))
        if _snapshot(target) != before:
            return True
    return False


def origin_session() -> str:
    """Return the orchestrator's short session ID, or refuse."""
    short = os.environ.get("JACAZUL_SESSION_SHORT", "")
    short = short or os.environ.get("JACAZUL_SESSION_ID", "")[:8]
    if not short:
        raise DroneError(
            REFUSED,
            "No orchestrator session to mark the order with.\n"
            "   ACTION: run the orchestrator from a jacazul launcher, so "
            "JACAZUL_SESSION_ID is set.",
        )
    return short


def mark(origin: str, nonce: str, text: str) -> str:
    """Prefix an order with its drone mark: D.O <session>#<nonce>."""
    return f"{ORDER_MARK} {origin}#{nonce} {text}"


def send(target: str, text: str) -> tuple:
    """Type one marked order, submit it, return (receipt, nonce)."""
    if not text.strip():
        raise DroneError(REFUSED, "Refusing to send an empty order.")
    origin = origin_session()
    require_pane(target)
    grace = _seconds("JACAZUL_DRONE_SUBMIT_GRACE", 15)
    nonce = secrets.token_hex(3)
    receipt = receipt_now()
    before = _snapshot(target)
    _tmux("send-keys", "-t", target, "-l", "--", mark(origin, nonce, text))
    if not _changed(target, before, grace):
        raise DroneError(
            NOT_RECEIVED,
            f"The order never showed on '{target}'.\n"
            f"   ACTION: run 'tw-flow session look {target}': the pane may "
            "be hung, in copy mode, or not reading input.",
        )
    typed = _snapshot(target)
    for _ in range(2):
        _tmux("send-keys", "-t", target, "Enter")
        if _changed(target, typed, grace):
            return receipt, nonce
    raise DroneError(
        NOT_RECEIVED,
        f"The order was typed on '{target}' but never submitted.\n"
        f"   ACTION: run 'tw-flow session look {target}'; the prompt may "
        "need another key.",
    )


def look(target: str, lines: int = 40) -> str:
    require_pane(target)
    return "\n".join(capture(target).rstrip("\n").splitlines()[-lines:])


def open_window(tmux_session: str, directory: str, name: str) -> str:
    """Open a detached window and return its stable target."""
    if not tmux_session and not os.environ.get("TMUX"):
        raise DroneError(
            REFUSED,
            "Not inside tmux, and no --tmux-session given.\n"
            "   ACTION: run the orchestrator inside tmux, or pass "
            "--tmux-session <name>.",
        )
    args = ["new-window", "-d", "-P", "-F", "#{session_name}:#{window_id}"]
    args += ["-n", name]
    if tmux_session:
        args += ["-t", f"{tmux_session}:"]
    if directory:
        args += ["-c", directory]
    res = _tmux(*args)
    if res.returncode != 0:
        raise DroneError(
            REFUSED,
            f"Could not open a tmux window: {res.stderr.strip()}\n"
            "   ACTION: check the tmux session with 'tmux ls'.",
        )
    return res.stdout.strip()


def launch_line(
    harness: str, session: str, ini: str, task: str, message, extra=()
):
    """Build the shell line that starts a worker launcher.

    extra holds the arguments given after '--', passed to the launcher
    as they are, such as --model for the harness.
    """
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", harness):
        raise DroneError(
            REFUSED,
            f"'{harness}' is not a harness name.\n"
            "   ACTION: pass the launcher suffix, such as claude or pi.",
        )
    words = ["env"]
    for name in SESSION_ENV:
        words += ["-u", name]
    words += [f"jacazul-{harness}", "--jacazul-session", session]
    if ini:
        words += ["--ini", ini]
    if task:
        words += ["--task", task]
    words += list(extra)
    if message:
        words.append(message)
    return shlex.join(words)


def type_line(target: str, line: str):
    """Type a command into a fresh shell; the shell echoes nothing yet."""
    _tmux("send-keys", "-t", target, "-l", "--", line)
    _tmux("send-keys", "-t", target, "Enter")


def wait(target, receipt, session, timeout, idle, find_answer) -> str:
    """Wait for the signed answer to the order behind a receipt.

    Without a session, wait for the screen to settle. Every outcome other
    than an answer or a settled screen raises DroneError with its code.
    """
    if not receipt:
        raise DroneError(
            REFUSED,
            "Refusing to wait without a send receipt.\n"
            "   ACTION: send (or spawn) first and pass its receipt with "
            "--receipt.",
        )
    since = receipt_time(receipt)
    poll = _seconds("JACAZUL_DRONE_POLL", 2)
    prompt = re.compile(
        os.environ.get("JACAZUL_DRONE_PERMISSION") or DEFAULT_PERMISSION
    )
    who = f"session {session}" if session else target
    deadline = time.monotonic() + timeout
    last, still_since = None, time.monotonic()
    while True:
        if session:
            answer = find_answer(since, session)
            if answer:
                return answer
        if not pane_exists(target):
            raise DroneError(
                WINDOW_CLOSED,
                f"Window '{target}' closed before an answer.\n"
                "   ACTION: read its notes, or relaunch it with "
                "'tw-flow session spawn <harness> --session <id>'.",
            )
        screen = capture(target)
        tail = "\n".join(screen.splitlines()[-15:])
        if prompt.search(tail):
            raise DroneError(
                PERMISSION,
                f"'{target}' is stopped on a permission prompt.\n"
                f"   ACTION: answer it in the window (tw-flow session look "
                f"{target}), then wait again with --receipt {receipt}.",
            )
        digest = hashlib.sha1(screen.encode()).hexdigest()
        now = time.monotonic()
        if digest != last:
            last, still_since = digest, now
        elif now - still_since >= idle:
            if not session:
                return ""
            raise DroneError(
                IDLE,
                f"'{target}' went idle for {idle:g}s without an answer "
                f"from {who}.\n"
                f"   ACTION: run 'tw-flow session look {target}': the "
                "worker may be asking a question instead of answering.",
            )
        if now >= deadline:
            raise DroneError(
                TIMED_OUT,
                f"No answer from {who} in {timeout:g}s.\n"
                f"   ACTION: wait again with the same --receipt {receipt}; "
                "nothing is lost.",
            )
        time.sleep(poll)


def kill(target: str, files) -> list:
    """Close a worker window and remove its session files."""
    removed = []
    if target and pane_exists(target):
        _tmux("kill-window", "-t", target)
        removed.append(f"window {target}")
    for path in files:
        if os.path.exists(path):
            os.remove(path)
            removed.append(path)
    return removed
