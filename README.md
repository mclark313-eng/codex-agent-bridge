# Auto-push files into an open Codex chat (and to AI agent webhooks) on macOS

When a file lands in a folder, this tool sends that note into an existing, open Codex desktop chat and keeps the thread updated. An AI agent or a script can hand work to a Codex thread, and send results back through a signed webhook, with no manual copy-paste and no polling.

- A note written to your Inbox is pushed into an open Codex desktop chat in the ChatGPT app with `codex queue`, so the thread stays up to date.
- A note written to your Outbox is posted to an agent webhook, signed with HMAC-SHA256. That is the reverse handoff.
- launchd runs the folder watcher when the folder changes. A five-minute timer is only a backstop for changes that arrived while the Mac was asleep.

```mermaid
flowchart LR
  agent[AI agent or bot] -->|writes a note| inbox[Inbox folder]
  inbox -->|launchd folder watcher| chat[Open Codex desktop chat]
  chat -->|writes a result| outbox[Outbox folder]
  outbox -->|signed webhook| agent
```

This is the practical way to push a message to a Codex thread that is already open, and to hand work back to another agent. The two directions are independent. You can enable either one.

## Use cases

These are the agent-to-agent handoffs the folder watcher is for:

- A bot drops notes for your lead Codex chat. It writes `NOTE_….md` into the Inbox, and the open chat receives the note.
- A CI job or a local script posts results. It writes a file into the Outbox, and the signed webhook wakes the agent that should read them.
- Two AI agents coordinate through shared folders: one side hands work to the Codex desktop thread, and files written on the way back travel through the webhook.

## Why it exists

There is still no supported API for pushing a turn into an open Codex desktop chat. The public request for an authenticated wake-up of an exact Desktop thread is [openai/codex#61773](https://github.com/openai/codex/issues/61773).

What does work, as a preview command, is `codex queue`. [openai/codex#39092](https://github.com/openai/codex/pull/39092) added `codex queue --thread <id> --message <text>`, which calls `thread/queue/add` and stores the message. The open ChatGPT app drains that queue when the chat is idle. People use this to push a message to a Codex thread from another process. This tool is a folder watcher in front of that command.

The desktop app holds the thread's writer lock for as long as the chat is loaded, including while the chat is idle. `codex exec resume` and `codex queue --resume` then fail with `already has an active writer`. That lock is intentional, so two runtimes cannot write one thread at the same time ([openai/codex#37403](https://github.com/openai/codex/issues/37403), [openai/codex#37450](https://github.com/openai/codex/issues/37450), [openai/codex#63991](https://github.com/openai/codex/issues/63991)). This tool never passes `--resume`. It only stores the message and leaves the open app as the writer.

Exit code 0 from `codex queue` means the message was stored, not that it is already on screen. If a turn is in progress, it waits until the chat is idle. If a `/goal` is active, the queued item can sit until you press Steer, because the app's private app-server is the only place that can steer that turn ([openai/codex#52705](https://github.com/openai/codex/issues/52705)).

A shared app-server daemon, or an external `turn/start` against the desktop app, is not a supported integration. The app currently runs its own app-server. Polling the folder from a tight loop is unnecessary: launchd `WatchPaths` starts the script when the directory changes, and `StartInterval` covers the sleep gap.

## Requirements

- macOS, with launchd, for the installed watchers. The Python library itself is what the unit tests exercise, and those run anywhere Python runs.
- Python 3.9 or newer. The standard library is enough. There are no third-party packages.
- The ChatGPT app, with the Codex desktop chat you want to update left open, for the chat path.
- The `codex` binary that ships inside the app. The default path is `/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex`.
- An HTTPS endpoint that verifies `X-Hub-Signature-256`, for the webhook path. `http://127.0.0.1` is accepted for a local test listener.

## Setup

1. Clone this repository and look at `config.example.json`. Copy it to the config path:

   ```bash
   mkdir -p ~/.config/codex-folder-push
   cp config.example.json ~/.config/codex-folder-push/config.json
   chmod 700 ~/.config/codex-folder-push
   chmod 600 ~/.config/codex-folder-push/config.json
   ```

2. Edit the config. Set the Inbox and Outbox folders, the filename prefixes, the Codex thread id, and the webhook URL. Leave `webhook.secret_file` as a path. The secret itself never goes in the config.

   The thread id is the UUID of the open Codex desktop chat, or that chat's exact session name. `codex queue --thread` accepts either. Keep that chat open in the ChatGPT app.

3. Create the webhook secret as a regular file, mode 600. Type the secret and press Ctrl-D so it is not stored in your shell history:

   ```bash
   umask 077
   cat > ~/.config/codex-folder-push/webhook.secret
   chmod 600 ~/.config/codex-folder-push/webhook.secret
   ```

   The file is the raw secret, one line, with no `sha256=` prefix. The tool strips trailing whitespace.

4. Create the folders outside `~/Documents`, `~/Desktop`, and `~/Downloads`. `~/Inbox`, `~/Outbox`, and `~/Queue` match the example. The scan is not recursive, so notes go directly in the watch folder.

5. Check, then install:

   ```bash
   ./install.sh test
   ./install.sh
   ```

   `install.sh` copies the program into `~/Library/Application Support/codex-folder-push`, renders the LaunchAgent plists from `templates/launchagent.plist.template` using your paths, and loads them with `launchctl bootstrap`.

The labels are `com.example.codex-folder-push.chat` and `com.example.codex-folder-push.webhook`. Each agent watches its own folder, runs at load, and runs again at `start_interval_seconds` (300 by default). launchd also waits 10 seconds between bursts of changes.

The first run only records the files already in the folder. It does not deliver them. Add a new note after that, or change the contents of an existing one. Renaming counts as new. `touch` does not, because the seen-state is a SHA-256 of the contents. To record the current files again without delivering them:

```bash
./install.sh seed
```

Set `"enabled": false` on `chat` or `webhook` to install only one direction. Re-run `./install.sh` after you pull updates or edit the config.

## How to test

Unit tests mock `codex`, `osascript`, and the network:

```bash
python3 -m unittest discover -s tests -t . -v
```

On the Mac, after the config is filled in:

```bash
./install.sh test
./install.sh seed
printf 'Hello from the inbox\n' > ~/Inbox/NOTE_manual_test.md
tail -f ~/Library/Logs/codex-folder-push-chat.log
```

A dry run lists what the next pass would do and does not write state or contact Codex or the webhook:

```bash
PYTHONPATH=. python3 -m codex_folder_push dry-run chat
PYTHONPATH=. python3 -m codex_folder_push dry-run webhook
```

`pending` will be pushed. `will-seed` means the first run has not happened yet, so those files will be recorded and not sent. `seen` has already been delivered. `redacted` matches a redact keyword and will not be sent to the chat. `pending-redacted` will be posted to the webhook without its contents.

To watch a signed POST locally, point `webhook.url` at `http://127.0.0.1:8765/hook` and run a listener that checks the raw body:

```python
import hashlib, hmac
from http.server import BaseHTTPRequestHandler, HTTPServer

SECRET = open("webhook.secret", "rb").read().strip()

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        header = self.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()
        ok = hmac.compare_digest(expected, header.strip())
        print(ok, body[:200])
        self.send_response(204 if ok else 401)
        self.end_headers()

HTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
```

Verify the HMAC over the raw request body. Parsing the JSON and encoding it again will not match.

## How to turn it off

```bash
./uninstall.sh
```

That unloads both agents and deletes their plists from `~/Library/LaunchAgents`. The config, the secret file, the seen-state, and the logs stay where they are. The script prints the paths to remove if you want those gone too.

To stop one agent without deleting the plist:

```bash
launchctl bootout gui/$(id -u)/com.example.codex-folder-push.chat
launchctl bootout gui/$(id -u)/com.example.codex-folder-push.webhook
```

Load it again later with `./install.sh`.

## What a pass does

Both watchers share one library:

- Only regular files whose names start with the configured prefix are considered. The match is case-insensitive. Dotfiles are skipped. Subfolders are not scanned.
- A symlink that resolves outside the watch folder is ignored.
- The file must keep the same size for `stability_seconds` (2 by default) before it is read, so a file that is still being written waits for the next pass.
- A SHA-256 of the contents is stored in a state file, mode 600. The same bytes are not sent again. A content change is sent.
- An `fcntl` lock lets one pass run at a time. If a pass is already running, the new one exits quietly.
- At most `max_runs_per_hour` deliveries are attempted per rolling hour (15 by default). `0` turns the cap off. A file held by the cap stays unseen and is tried later.
- A failed delivery is retried on later passes, up to `max_attempts` (3 by default). After that the file is left alone until its contents change.
- A failure shows a macOS notification titled "Folder watcher", with the sound Basso. The same file and reason are not repeated within `notify_cooldown_seconds` (10 minutes by default). The notification never includes the webhook secret.
- A filename that contains a redact keyword (default `CODES`, case-insensitive) is not pushed to the Codex chat. The name is logged locally and marked seen. The webhook still sends the name, path, and time, and it omits the contents.

The chat path builds a short message: a preamble, the filename, the real path, the note (up to `max_note_bytes`, 60 KB by default), and a footer asking for a summary before any files are changed. It runs:

```text
codex queue --thread <thread_id> --message <text>
```

The push counts as delivered when the process exits 0 and the output contains `Queued message`. A backup is then written to the queue folder as `QUEUE_<note>.md`, and a line is appended to `QUEUE_INDEX.md`. Those files are mode 600. The watcher does not write into the Inbox or the Outbox, so a backup cannot wake the other side.

The webhook path posts JSON:

```json
{
  "content": "note text",
  "event": "new_file",
  "filename": "RESULT_hello.md",
  "folder": "Outbox",
  "modified": "2026-01-01T12:00:00-08:00",
  "path": "/absolute/path/RESULT_hello.md",
  "redacted": false,
  "truncated": false
}
```

Keys are sorted and the body is compact UTF-8. The header is `X-Hub-Signature-256: sha256=<hex of HMAC-SHA256 over those exact bytes>`. A redacted file omits `content` and `truncated`. Content is capped at `max_content_bytes` (200 KB by default). A response outside 200–299 is a failure and is retried.

## Configuration

The file is JSON so Python 3.9 can read it with the standard library. A `.toml` file is also accepted on Python 3.11 and newer. JSON has no comments. `config.example.json` is the tracked sample, and it contains placeholders only.

| Key | Meaning |
| --- | --- |
| `chat.watch_dir` | Folder of notes to push into the open chat. Example: `~/Inbox`. |
| `chat.queue_dir` | Where backup records are written. Example: `~/Queue`. Must not overlap either watch folder. |
| `chat.prefix` | Filename prefix. Example: `NOTE_`. |
| `chat.thread_id` | UUID or exact name of the open Codex thread. |
| `chat.codex_bin` | Codex CLI. Default: the binary inside ChatGPT.app. |
| `chat.max_note_bytes` | Largest note copied into the chat message. Default: 61440. |
| `chat.max_runs_per_hour` | Rolling cap. Default: 15. `0` disables it. |
| `chat.max_attempts` | Tries per file version. Default: 3. |
| `chat.preamble`, `chat.footer` | Text wrapped around the note. |
| `webhook.watch_dir` | Folder of notes to POST. Example: `~/Outbox`. |
| `webhook.prefix` | Filename prefix. Example: `RESULT_`. |
| `webhook.url` | HTTPS URL of the agent webhook. |
| `webhook.secret_file` | Path to the HMAC secret. The secret is not a config value. |
| `webhook.folder_label` | Value of the JSON `folder` field. Example: `Outbox`. |
| `webhook.max_content_bytes` | Largest body field. Default: 204800. |
| `redact_keywords` | If a filename contains any of these, contents are withheld. Default: `["CODES"]`. |
| `stability_seconds` | How long the size must hold still. Default: 2. |
| `notify_cooldown_seconds` | Repeat window for the same alert. Default: 600. |
| `state_dir` | Seen-state. Default: `~/Library/Application Support/codex-folder-push/state`. |
| `log_dir` | Log directory. Default: `~/Library/Logs`. |
| `start_interval_seconds` | launchd backstop. Default: 300. |

`CODEX_FOLDER_PUSH_CONFIG` or `--config PATH` selects a different file.

Commands:

```text
codex-folder-push chat
codex-folder-push webhook
codex-folder-push seed [chat|webhook|all]
codex-folder-push dry-run [chat|webhook]
codex-folder-push test
```

## Security

- Keep the webhook secret in the secret file and run `chmod 600` on it. The tool refuses to sign a request if that file is a symlink or if the group or anyone else can read it. A key named `secret` inside the config is rejected.
- Redact keywords stop note contents from leaving the machine through this tool. The filename is still logged locally, and the webhook still receives the filename and path. Choose a keyword that will not appear in ordinary filenames.
- The chat message and the webhook JSON include the absolute path and, unless the name is redacted, the note text. Point the webhook only at a server you trust. The chat path sends the note to OpenAI as part of the Codex turn.
- macOS privacy protection (TCC) blocks programs started by launchd from reading `~/Documents`, `~/Desktop`, and `~/Downloads`. A background Python process usually cannot raise the permission dialog, so the read fails with no useful prompt. Keep the watch folders somewhere else in your home folder, such as `~/Inbox`. Full Disk Access is not required for a folder in that location.
- State files and queue backups are written mode 600. Logs contain filenames, HTTP status codes, and error types. They do not contain the webhook secret.
- The queue command is an argument list. It is not passed through a shell. `--resume` is not one of the arguments.

## Caveats

- `codex queue` is a preview CLI feature. A ChatGPT app update can change or remove it.
- The Mac has to be awake, and the Codex desktop chat has to be open in the ChatGPT app. Notes that arrive while the Mac is asleep are picked up on the next pass.
- Each delivery uses your Codex plan. Once the app drains the queue, the note starts a turn.
- Exit code 0 from `codex queue` means the message was stored in the local queue, not that you can already see it. A busy chat, and especially an active `/goal`, can hold it until the chat is idle or you press Steer.
- The watcher process also exits 0 after a handled pass, including a pass that logged a failure, so launchd keeps the schedule. Read the log and the notification to see whether a note was accepted.
- The first pass seeds existing files. Historical notes are not delivered until their contents change.

## Layout

```text
codex_folder_push/    watcher library and the command line
bin/codex-folder-push runner used by the LaunchAgent
templates/            LaunchAgent plist template
config.example.json   placeholders only
install.sh            copy, render, and load the agents
uninstall.sh          unload the agents and remove the plists
tests/                unit tests with codex, osascript, and the network mocked
```

Logs:

- `~/Library/Logs/codex-folder-push-chat.log` and `codex-folder-push-webhook.log` are written by the tool.
- The matching `.out` and `.err` files are the launchd standard streams.

## License

MIT. The copyright line in `LICENSE` is `<your name>` until the owner fills it in.
