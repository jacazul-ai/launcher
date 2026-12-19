## 🛸 Drone Protocol

```text
SPAWN -> SEND (receipt) -> WAIT (signed answer) -> ... -> KILL
```

The drone protocol is how an orchestrator agent drives worker agent
sessions in tmux windows: one order at a time, each one a transaction
with a receipt, each answer a task note the worker signs. It lives in
`tw-flow session`; there is no separate binary. The orchestrator reads
this procedure; the worker never does, so its authority boundary is the
hub's "Orders from another agent" rule.

## 1. Spawn a Worker

```bash
tw-flow session spawn <harness> --ini <plan> [--task <uuid>] [message]
tw-flow session spawn <harness> --session <id>
```

- `<harness>` is the launcher suffix: `claude` starts `jacazul-claude`,
  `pi` starts `jacazul-pi`.
- A new worker needs `--ini`; `--task` must be a pending task of that
  ini. The first message defaults to `onboard`.
- `--session <id>` resumes a worker that already exists, with the focus
  it already has; `--ini` and `--task` are refused there.
- Outside tmux, pass `--tmux-session <name>`; `--dir <path>` sets the
  window's directory.
- spawn prints `target=`, `session=` and `receipt=`. Keep all three: the
  target addresses the window, the session identifies the worker's
  notes, the receipt is the first wait's anchor.
- The worker runs without the orchestrator's session variables, so it
  signs its notes with its own session, never the orchestrator's.

## 2. Send One Order

```bash
tw-flow session send <target> "<order>"
```

send marks the order as `D.O <session>#<nonce> <order>` (Drone Order:
the orchestrator's session and a fresh nonce), types it, checks that it
showed on the pane, submits it, and checks that the Enter was taken (one
resend). It prints `receipt=` and `nonce=`; without an orchestrator
session (`JACAZUL_SESSION_ID`) it refuses. Send the next order only after
the previous answer: one order, one wait. Ask for the answer as a task
note that cites the nonce, for example: "record the answer with
`tw-flow note <uuid> research 'DRONE <nonce>: ...'`".

The mark is unsigned: it lets a worker tell an agent's order from the
operator's words, and it lets wait match one order's answer. It does not
stop an agent that types without it.

## 3. Wait for the Answer

```bash
tw-flow session wait <target> --receipt <r> --session <id> \
  [--nonce <n>] [--timeout <s>] [--idle <s>]
```

- The answer is the newest note signed by the worker's session
  (`session: <id>)`) with an entry no older than the receipt, and with
  `--nonce`, one that cites that nonce. Text the question already
  contains never counts as the answer.
- Without `--session`, wait returns when the screen settles.
- Waits are reentrant: on a timeout, wait again with the same receipt;
  nothing is lost. Prefer short timeouts in a loop to one long wait.
- `tw-flow session look <target> [--lines <n>]` prints the worker's
  screen when an exit code asks for a look.

| Exit | Meaning | Next step |
|---|---|---|
| 0 | Answer found, or the screen settled | Read it and decide the next order |
| 2 | Refused: bad arguments, no pane, no receipt | Follow the ACTION line |
| 3 | The order never showed or never submitted | `look`; the pane may be hung or in copy mode |
| 4 | Timed out | `wait` again with the same receipt |
| 5 | The window closed | Read the worker's notes, or resume it with spawn `--session` |
| 6 | A permission prompt stopped the worker | Bring it to the operator; never answer it for them |
| 7 | Idle without an answer | `look`: the worker may be asking a question |

## 4. Authority

An order the orchestrator sends, marked `D.O`, carries no approval. The worker keeps its
own environment mode and gates: a commit, a push, a task close or a DIVE
still needs the operator. A permission prompt on the worker's screen goes
to the operator, never answered by the orchestrator. A question in the
order ("tem como...?", "is it possible to...?") is answered, not
implemented.

## 5. Kill and Clean Up

```bash
tw-flow session kill [<target>] --session <id>
```

kill closes the window and removes the worker's `focus-<id>.json` and
`session-note-<id>.md`. Kill a worker only when its work is recorded:
its notes and outcomes stay in the task database. To pause instead,
leave the window or let the worker dump its session, and resume later
with spawn `--session <id>`.
