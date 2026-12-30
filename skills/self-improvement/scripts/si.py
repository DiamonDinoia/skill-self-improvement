#!/usr/bin/env python3
"""Backup, restore, removed-rule, evidence and hook helpers for skill self-improvement."""

import argparse
import datetime
import json
import os
import re
import shlex
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile


def out(msg, err=False):
    print(msg, file=sys.stderr if err else sys.stdout)

def named(given, resolved):
    # report the path the caller passed; add the resolved one only when it differs
    return given if given == resolved else "%s (%s)" % (given, resolved)

def check_regular(path):
    # a FIFO, socket or device can block or grow forever; refuse it loudly
    st = os.lstat(path)
    if not (stat.S_ISREG(st.st_mode) or stat.S_ISLNK(st.st_mode)):
        raise shutil.SpecialFileError("%s is not a regular file" % path)

def copy_entry(src, dst):
    # symlinks stay symlinks in every copy
    # each branch reserves DST at create time and never replaces a taken name
    if os.path.islink(src):
        os.symlink(os.readlink(src), dst)
    elif os.path.isdir(src):
        os.mkdir(dst)  # the reservation; a taken name raises FileExistsError
        try:
            for root, _, names in os.walk(src):
                for name in names:
                    check_regular(os.path.join(root, name))  # refuse before the fill
            shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
        except BaseException:
            discard(dst)  # the reserved name is ours alone
            raise
    else:
        check_regular(src)  # refuse before any destination is reserved
        # O_EXCL reserves the name; copy bytes and metadata into that file
        os.close(os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))
        try:
            shutil.copyfile(src, dst)
            shutil.copystat(src, dst)
        except BaseException:
            discard(dst)  # the reserved name is ours alone
            raise


def unique_path(base):
    path, counter = base, 1
    while os.path.lexists(path):
        path = "%s-%d" % (base, counter)
        counter += 1
    return path


def copy_entry_fresh(src, base):
    """Copy src to a fresh name at base. Return the copy path."""
    # the create inside copy_entry reserves the name; a clash retries the next suffix
    path, counter = unique_path(base), 1
    while True:
        try:
            copy_entry(src, path)
            return path
        except FileExistsError:
            if not os.path.lexists(path):
                raise  # the fill failed after its cleanup, not a name clash
            path = "%s-%d" % (base, counter)
            counter += 1


def fresh_name(src, base):
    """Reserve a fresh name at base for a rename of src. Return the name."""
    # the rename after this replaces only the reservation, never other data
    path, counter = unique_path(base), 1
    while True:
        try:
            if os.path.isdir(src):
                os.mkdir(path)  # empty dir: a rename can replace it
            else:
                os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))
            return path
        except FileExistsError:
            path = "%s-%d" % (base, counter)
            counter += 1


def inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def remove_entry(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.unlink(path)


def discard(path):
    try:
        if os.path.lexists(path):
            remove_entry(path)
    except OSError:
        pass


def make_backup(src, dest):
    """Copy src into dest as NAME-YYYYmmddTHHMMSS. Return the copy path."""
    name = os.path.basename(os.path.normpath(src))
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S")
    return copy_entry_fresh(src, os.path.join(dest, name + "-" + stamp))

def helper_copy(path):
    """Copy the running helper beside the backup tree. Return the path to call."""
    # the copy survives any change to the live helper: a replacement, a
    # symlink inside SRC, or SRC being the helper file itself
    live = os.path.realpath(__file__)
    dst = os.path.join(os.path.dirname(path),
                       ".si-helper-%s.py" % os.path.basename(path))
    try:
        with open(live, "rb") as fh:
            data = fh.read()
        # O_EXCL: never overwrite or write through a symlink at the copy path
        fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o755)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(dst, 0o755)  # the umask must not strip the exec bit
        return dst
    except OSError as exc:
        # the backup is done; the fallback line runs the live helper
        out("backup: helper copy not written: %s" % exc, err=True)
        return live


def cmd_backup(src, dest):
    # a symlinked SRC copies the target tree, so the backup holds data
    given_dest = dest
    src = os.path.realpath(src)
    dest = os.path.realpath(dest)
    if inside(dest, src):
        out("backup: --dest is inside src: %s" % named(given_dest, dest), err=True)
        return 2
    try:
        os.makedirs(dest, exist_ok=True)
        path = make_backup(src, dest)
    except OSError as exc:
        out("backup: %s" % exc, err=True)
        return 2
    out("backup: %s" % shlex.quote(path))
    helper = helper_copy(path)
    out("restore: python3 %s restore %s %s" % (
        shlex.quote(helper), shlex.quote(path), shlex.quote(src)))
    return 0


def cmd_restore(backup_path, src):
    # resolve both once: every check and every write below uses the real paths
    given_backup = backup_path
    backup_path = os.path.realpath(backup_path)
    # a symlinked SRC restores into the target tree, so the link stays
    src = os.path.realpath(src)
    if not os.path.lexists(backup_path):
        out("restore: no such backup: %s" % named(given_backup, backup_path), err=True)
        return 2
    if inside(backup_path, src):
        out("restore: backup is inside src: %s" % named(given_backup, backup_path), err=True)
        return 2
    if inside(src, backup_path):
        # a copy of BACKUP would swallow the staging tree beside SRC
        out("restore: src is inside backup: %s" % named(given_backup, backup_path), err=True)
        return 2
    if os.path.lexists(src):
        # keep the current SRC before the replace step
        # shortcut: with a missing SRC no pre-restore backup exists, upgrade when a caller needs it
        try:
            pre = make_backup(src, os.path.dirname(backup_path))
        except OSError as exc:
            out("restore: %s" % exc, err=True)
            return 1
        out("backup: %s" % shlex.quote(pre))
    # build the restored tree beside SRC, then swap it in: SRC keeps its
    # content until the swap succeeds
    parent = os.path.realpath(os.path.dirname(src) or ".")
    try:
        new = copy_entry_fresh(backup_path, os.path.join(
            parent, ".si-restore-new-" + os.path.basename(src)))
    except OSError as exc:
        out("restore: %s" % exc, err=True)
        return 1
    try:
        if os.path.lexists(src):
            old = fresh_name(src, os.path.join(
                parent, ".si-restore-old-" + os.path.basename(src)))
            try:
                os.rename(src, old)
            except OSError:
                discard(old)  # only the reservation is there, SRC stays
                raise
            try:
                os.rename(new, src)
            except OSError as exc:
                try:
                    os.rename(old, src)  # roll back
                except OSError:
                    # both renames failed: name the stranded trees, keep both
                    out("restore: %s" % exc, err=True)
                    out("restore: old content is at %s; the copy at %s is also kept"
                        % (old, new), err=True)
                    return 1
                raise
            try:
                remove_entry(old)
            except OSError as exc:
                # old may be half-deleted, so the swapped-in tree stays
                out("restore: old tree not removed: %s" % exc, err=True)
                return 1
        else:
            os.rename(new, src)
    except OSError as exc:
        discard(new)
        out("restore: %s" % exc, err=True)
        return 1
    return 0


ESC = {'"': '"', "\\": "\\", "t": "\t", "n": "\n",
       "a": "\a", "b": "\b", "f": "\f", "v": "\v", "r": "\r"}

# a GNU diff or git header appends the timestamp after a tab; tolerate the
# space-separated form only as a full date-time at the end of the line
TS = (r"(?:\t| )(?:\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:\.\d+)?(?: [+-]\d{4})?"
      r"|[A-Z][a-z]{2} [A-Z][a-z]{2} +\d{1,2} \d{2}:\d{2}:\d{2} \d{4})$")

def diff_path(head):
    # git C-quotes unusual names; a GNU diff header can append a timestamp
    if head.startswith('"'):
        out, i = bytearray(), 1
        while i < len(head) and head[i] != '"':
            c = head[i]
            if c == "\\" and i + 1 < len(head):
                n = head[i + 1]
                if n in ESC:
                    out += ESC[n].encode("utf-8", "surrogateescape")
                    i += 2
                    continue
                if n in "01234567":
                    j = i + 1
                    while j < len(head) and j < i + 4 and head[j] in "01234567":
                        j += 1
                    out.append(int(head[i + 1:j], 8) & 0xFF)
                    i = j
                    continue
            out += c.encode("utf-8", "surrogateescape")
            i += 1
        # octal escapes are UTF-8 bytes, so decode them together
        head = out.decode("utf-8", "surrogateescape")
    else:
        head = re.sub(TS, "", head)
    return head[2:] if head.startswith("a/") else head


def cmd_removed_rules(diff_arg):
    if diff_arg == "-":
        text = sys.stdin.read()
    else:
        try:
            with open(diff_arg, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError as exc:
            out("removed-rules: %s" % exc, err=True)
            return 2
    path, old_line = None, 0
    for line in text.splitlines():
        if line.startswith("--- "):
            path = diff_path(line[4:])
        elif line.startswith("@@ "):
            m = re.match(r"@@ -(\d+)", line)
            old_line = int(m.group(1)) if m else 0
        elif line.startswith("-"):
            content = line[1:]
            if content.strip():
                out("%s:%d: %s" % (path, old_line, content))
            old_line += 1
        elif line.startswith("+") or line.startswith("\\"):
            pass
        else:
            old_line += 1
    return 0


# --- session-end hook ---
# Defaults; the SI_* environment keys are the test seams for each one.
HOOK_LOG = "~/.hermes/state/self-improvement/hook.log"
STATE_DB = "~/.hermes/state.db"
SKILL_ROOTS = "~/.hermes/skills:~/.claude/skills:~/.codex/skills:~/repos/skills"
PROPOSALS_HEADER = (
    "# Proposals\n\n"
    "Each entry is a lead from one session, not a tested change. Do not apply an entry to a\n"
    "skill file. A lead goes into a skill only through a self-improvement loop run on a task\n"
    "that shows the fault.\n\n"
)
DRAFTER_MODEL = "Qwen/Qwen3.8-27B-FP8"
JUDGE_MODEL = "moonshotai/Kimi-K3"

SECRET_SUBS = [
    (re.compile(r"(?i)(bearer\s+)[^\s\"']+"), r"\1[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{6,}"), "sk-[REDACTED]"),
    (re.compile(r"(?i)([A-Za-z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Za-z0-9_]*)"
                r"\s*[=:]\s*(\"[^\"]*\"|'[^']*'|\S+)"), r"\1=[REDACTED]"),
]

def redact(text):
    # secrets must never reach a model call or a proposal
    for pat, repl in SECRET_SUBS:
        text = pat.sub(repl, text)
    return text

def json_list(text):
    # pull the JSON array out of a model reply that can wrap it in fences or prose
    text = re.sub(r"```[a-zA-Z]*", "", text)
    fallback = []
    for start, ch in enumerate(text):
        if ch != "[":
            continue
        end = text.find("]", start)
        while end >= 0:
            try:
                data = json.loads(text[start:end + 1])
            except ValueError:
                end = text.find("]", end + 1)
                continue
            if isinstance(data, list):
                if data and isinstance(data[0], dict):
                    return data
                if not fallback:
                    fallback = data
            break
    return fallback

def clip(text, budget=60000):
    if len(text) <= budget:
        return text
    return text[:budget * 2 // 3] + "\n...[transcript clipped]...\n" + text[-budget // 3:]

def prompt_section(title):
    # one "## <title>" block of references/prompts.md builds each prompt
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)),
                        os.pardir, "references", "prompts.md")
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    marker = "\n## " + title + "\n"
    start = text.find(marker)
    if start < 0:
        raise ValueError("no section %r in prompts.md" % title)
    end = text.find("\n## ", start + len(marker))
    return text[start + len(marker):end if end >= 0 else len(text)].strip()

def drafter_prompt(excerpt):
    return (
        "# THE WORK\n"
        "You read the transcript of one finished agent session. Find the skill faults the "
        "session showed. A fault is a missing, wrong or ignored instruction in one loaded "
        "skill, not a one-off slip.\n"
        "Write one conclusion per fault. Reply with only a JSON array. Each element has the "
        'keys "skill", "finding", "proposed_change" and "evidence". The evidence is one '
        "verbatim quote from the transcript. Reply with [] when the transcript shows no "
        "fault. Do not invent a fault or a quote.\n\n"
        + prompt_section("Generalize rule")
        + "\n\n# TRANSCRIPT\n" + excerpt + "\n")

def judge_prompt(excerpt, conclusions):
    return (
        "# THE WORK\n"
        "You are the independent judge. A drafter read the transcript below and wrote the "
        "conclusions under CONCLUSIONS. Decide each conclusion on your own reading. Accept a "
        "conclusion only when its evidence quote supports its finding and its proposed change "
        "would have prevented the fault. Reply with only a JSON array, one element per "
        'conclusion in the same order, each {"verdict": "accept" or "reject", "reason": '
        '"<one line>"}.\n\n'
        + prompt_section("Reviewer")
        + "\n\n# CONCLUSIONS\n" + json.dumps(conclusions, indent=1)
        + "\n\n# TRANSCRIPT\n" + excerpt + "\n")

def model_call(prompt, model):
    # one hermes chat call; SI_HOOK_ACTIVE stops the hook from recursing into this script
    fd, path = tempfile.mkstemp(suffix=".md")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(prompt)
    try:
        env = dict(os.environ, SI_HOOK_ACTIVE="1")
        # low is the one level both flatiron models accept (Qwen: xhigh/medium/low, Kimi: low/high/max)
        res = subprocess.run(
            [os.environ.get("SI_HERMES", "hermes"), "chat", "-Q",
             "--query-file", path, "-m", model, "--provider", "flatiron",
             "--reasoning", "low", "--max-turns", "1"],
            capture_output=True, text=True, timeout=900, env=env)
    finally:
        os.unlink(path)
    if res.returncode != 0 and not res.stdout.strip():
        raise RuntimeError("hermes chat failed: %s"
                           % (res.stderr + res.stdout).strip()[:400])
    if res.returncode != 0:
        # a bounded run can stop after the answer; the answer still counts
        with open(hook_log(), "a", encoding="utf-8") as fh:
            fh.write("hook model %s: hermes chat rc=%d\n" % (model, res.returncode))
    return res.stdout

def skill_view_names(tool_calls):
    names = []
    try:
        items = json.loads(tool_calls)
    except ValueError:
        return names
    for item in items:
        fn = item.get("function", {})
        if fn.get("name") != "skill_view":
            continue
        try:
            name = json.loads(fn.get("arguments", "{}")).get("name")
        except ValueError:
            continue
        if name:
            names.append(name)
    return names

def hermes_transcript(db_path, session_id):
    """Return (text, skill names, skip reason) for one session of state.db."""
    con = sqlite3.connect("file:%s?mode=ro" % os.path.realpath(db_path), uri=True)
    try:
        row = con.execute(
            "SELECT source, created_source, parent_session_id FROM sessions WHERE id=?",
            (session_id,)).fetchone()
        if row is None:
            return "", [], "no such session"
        source, created_source, parent = row
        if parent:
            return "", [], "child session"
        if "oneshot" in (source, created_source) or "cron" in (source, created_source):
            return "", [], "one-shot or cron session"
        parts, names = [], []
        for role, content, tool_calls in con.execute(
                "SELECT role, content, tool_calls FROM messages"
                " WHERE session_id=? ORDER BY timestamp, id", (session_id,)):
            if content:
                parts.append("%s: %s" % (role, content))
            if tool_calls:
                names += skill_view_names(tool_calls)
        return "\n".join(parts), names, ""
    finally:
        con.close()

def claude_transcript(path):
    parts, names = [], []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            msg = item.get("message") or {}
            for block in (msg.get("content") or []):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text" and block.get("text"):
                    parts.append("%s: %s" % (msg.get("role", "?"), block["text"]))
                elif block.get("type") == "tool_use" and block.get("name") == "Skill":
                    name = ((block.get("input") or {}).get("skill") or "").split(",")[0].strip()
                    if name:
                        names.append(name)
    return "\n".join(parts), names

SKILL_MD = re.compile(r'([^\s"\'\\]+/([^/"\s\'\\]+)/SKILL\.md)')

def codex_transcript(path):
    # a SKILL.md read names the skill by the path the tool call carried
    parts, names = [], []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            payload = item.get("payload") or {}
            if payload.get("type") == "function_call":
                for m in SKILL_MD.finditer(payload.get("arguments", "")):
                    names.append(m.group(1))
            elif payload.get("type") == "message":
                for block in (payload.get("content") or []):
                    if isinstance(block, dict) and block.get("text"):
                        parts.append("%s: %s" % (payload.get("role", "?"), block["text"]))
    return "\n".join(parts), names

def skill_dirs(hint, roots):
    # a loader can hand a path (Codex) or a bare name (Hermes, Claude)
    if os.path.isdir(hint):
        return [hint] if "SKILL.md" in os.listdir(hint) else []
    found = []
    for root in roots:
        root = os.path.expanduser(root)
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            rel = os.path.relpath(dirpath, root)
            depth = 0 if rel == "." else rel.count(os.sep) + 1
            dirnames[:] = sorted(d for d in dirnames if d != ".git" and depth < 3)
            if os.path.basename(dirpath) == hint and "SKILL.md" in filenames:
                found.append(dirpath)
    return found

def git_origin(path):
    try:
        res = subprocess.run(["git", "-C", path, "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=10)
    except OSError:
        return ""
    return res.stdout.strip() if res.returncode == 0 else ""

def skill_repo(skill_dir):
    # the skill must live in a DiamonDinoia skill- repo on github.com
    root = os.path.realpath(skill_dir)
    while True:
        if os.path.exists(os.path.join(root, ".git")):
            origin = git_origin(root)
            return root if "github.com" in origin and "DiamonDinoia/skill-" in origin else None
        parent = os.path.dirname(root)
        if parent == root:
            return None
        root = parent

def qualifying(hints, roots):
    kept, seen = [], set()
    for hint in hints:
        name = os.path.basename(os.path.normpath(hint))
        if name in seen:
            continue
        seen.add(name)
        for cand in skill_dirs(hint, roots):
            repo = skill_repo(cand)
            if repo:
                kept.append((name, os.path.realpath(cand), repo))
                break
    return kept

def hook_log():
    return os.environ.get("SI_HOOK_LOG") or os.path.expanduser(HOOK_LOG)

def append_proposals(target_dir, meta, conclusions):
    os.makedirs(target_dir, exist_ok=True)
    path = os.path.join(target_dir, "proposals.md")
    new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8") as fh:
        if new:
            fh.write(PROPOSALS_HEADER)
        for c in conclusions:
            fh.write("## %s hook %s session %s\n" % (meta["date"], meta["harness"], meta["session"]))
            fh.write("- skill: %s\n" % c.get("skill", ""))
            fh.write("- drafter: %s\n" % meta["drafter"])
            fh.write("- judge: %s\n" % meta["judge"])
            fh.write("- finding: %s\n" % c.get("finding", ""))
            fh.write("- proposed change: %s\n" % c.get("proposed_change", ""))
            fh.write("- evidence: %s\n" % json.dumps(c.get("evidence", "")))

def run_worker(payload, harness):
    session_id = payload.get("session_id") or ""
    log = hook_log()

    def note(msg):
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "a", encoding="utf-8") as fh:
            fh.write("%s hook %s session %s: %s\n"
                     % (datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        harness, session_id, msg))

    try:
        if harness == "hermes":
            text, names, skip = hermes_transcript(
                os.environ.get("SI_STATE_DB") or os.path.expanduser(STATE_DB), session_id)
            if skip:
                note("skip: " + skip)
                return 0
        elif harness == "claude":
            text, names = claude_transcript(payload.get("transcript_path", ""))
        else:
            text, names = codex_transcript(payload.get("transcript_path", ""))
        roots = (os.environ.get("SI_SKILL_ROOTS") or SKILL_ROOTS).split(os.pathsep)
        kept = qualifying(names, roots)
        if not kept:
            note("skip: no skill in a github.com/DiamonDinoia/skill- repo was loaded")
            return 0
        excerpt = redact(clip(text))
        drafter = [redact_obj(c) for c in json_list(model_call(drafter_prompt(excerpt), DRAFTER_MODEL))]
        if not drafter:
            note("no conclusions")
            return 0
        verdicts = json_list(model_call(judge_prompt(excerpt, drafter), JUDGE_MODEL))
        accepted = [c for i, c in enumerate(drafter)
                    if i < len(verdicts) and str(verdicts[i].get("verdict", "")).lower() == "accept"]
        meta = {
            "date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "session": session_id, "harness": harness,
            "drafter": DRAFTER_MODEL, "judge": JUDGE_MODEL,
        }
        target = os.environ.get("SI_PROPOSALS_DIR")
        by_repo = {}
        for c in accepted:
            repo = next((r for n, _, r in kept if n == c.get("skill")), kept[0][2])
            by_repo.setdefault(target or repo, []).append(c)
        for dir_name, conclusions in by_repo.items():
            append_proposals(dir_name, meta, conclusions)
        note("conclusions %d accepted %d" % (len(drafter), len(accepted)))
    except Exception as exc:
        note("error: %s" % exc)
    return 0

def redact_obj(item):
    return {k: redact(v) if isinstance(v, str) else v for k, v in item.items()}

def cmd_hook(harness, worker):
    # SI_HOOK_ACTIVE is set on every model call this hook starts
    if "SI_HOOK_ACTIVE" in os.environ:
        return 0
    payload_text = sys.stdin.read()
    if worker:
        try:
            payload = json.loads(payload_text or "{}")
        except ValueError:
            out("hook: payload is not JSON", err=True)
            return 2
        return run_worker(payload, harness)
    log = hook_log()
    os.makedirs(os.path.dirname(log), exist_ok=True)
    logfh = open(log, "ab")
    try:
        proc = subprocess.Popen(
            [sys.executable, os.path.realpath(__file__), "hook", "--harness", harness, "--worker"],
            stdin=subprocess.PIPE, stdout=logfh, stderr=logfh, start_new_session=True)
        proc.stdin.write(payload_text.encode("utf-8", "surrogateescape"))
        proc.stdin.close()
    except OSError as exc:
        out("hook: worker not started: %s" % exc, err=True)
        return 1
    finally:
        logfh.close()
    return 0

EFFECTS = ("helped", "hurt", "no observed effect", "confounded")


def live_runs(run, names):
    """The run folders among NAMES that are inside RUN and hold a trajectory."""
    # a run that left no trajectory is not evidence
    live = set()
    for name in names:
        path = os.path.realpath(os.path.join(run, name))
        log = os.path.join(path, "trajectory.md")
        if inside(path, run) and os.path.isfile(log) and os.path.getsize(log):
            live.add(path)
    return live


def effect_errors(body, run):
    """Compare the claimed effect of an entry with the runs that it names."""
    field = {k: v.strip() for k, v in re.findall(r"^(Effect|With|Without):(.*)$", body, re.M)}
    effect = field.get("Effect")
    if effect not in EFFECTS:
        return ["the Effect line is not one of: %s" % ", ".join(EFFECTS)]
    no_entry = re.search(r"^NO_ENTRY\b", body, re.M)
    if effect in ("no observed effect", "confounded"):
        return [] if no_entry else ["effect '%s' needs NO_ENTRY in place of a lesson" % effect]
    if no_entry:
        return ["effect '%s' contradicts NO_ENTRY" % effect]
    changed, other = (live_runs(run, field.get(k, "").split()) for k in ("With", "Without"))
    # a baseline run never has the change
    changed = {p for p in changed if not inside(p, os.path.join(run, "probes", "baseline"))}
    if min(len(changed), len(other)) < 2 or changed & other:
        return ["effect '%s' needs 2 live candidate runs on the With line and 2 other live runs on"
                " the Without line, as paths in the run folder with spaces between them" % effect]
    return []


def cmd_evidence(lessons, data):
    # the last L-NNN entry is the record of this adoption; it must cite a contrast run
    try:
        with open(lessons, encoding="utf-8") as fh:
            parts = re.split(r"^## (L-\d+)[ \t]*$", fh.read(), flags=re.M)
    except OSError as exc:
        out("evidence: %s" % exc, err=True)
        return 2
    if len(parts) < 3:
        out("evidence: %s has no L-NNN entry" % lessons, err=True)
        return 1
    lid, body = parts[-2], parts[-1]
    m = re.search(r"^Evidence:[ \t]*(\S+)", body, re.M)
    if not m:
        out("evidence: %s has no Evidence line" % lid, err=True)
        return 1
    cited = m.group(1)
    seg = cited.split("/")
    if len(seg) < 2 or seg[0] != "runs" or not seg[1] or ".." in seg:
        out("evidence: %s cites %s, not a path under runs/RUN_ID/" % (lid, cited), err=True)
        return 1
    run = os.path.join(data, "runs", seg[1])
    probes = os.path.join(run, "probes")
    baseline = os.path.join(probes, "baseline")
    errors = []
    if not os.path.exists(os.path.join(data, cited)):
        errors.append("cited path %s does not exist" % cited)
    if not (os.path.isdir(baseline) and live_runs(baseline, os.listdir(baseline))):
        errors.append("run %s has no baseline probe" % seg[1])
    if not (os.path.isdir(probes) and live_runs(probes, set(os.listdir(probes)) - {"baseline"})):
        errors.append("run %s has no candidate probe" % seg[1])
    if not os.path.isfile(os.path.join(run, "winner.diff")):
        errors.append("run %s has no winner.diff" % seg[1])
    errors += effect_errors(body, run)
    for e in errors:
        out("evidence: %s: %s" % (lid, e), err=True)
    if errors:
        return 1
    out("evidence: %s cites run %s: it holds live baseline and candidate probes and winner.diff"
        % (lid, seg[1]))
    return 0

def main(argv=None):
    # a name can carry raw bytes: write them back unchanged instead of raising
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if reconf is not None:
            reconf(encoding="utf-8", errors="surrogateescape")
    parser = argparse.ArgumentParser(prog="si.py")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("backup")
    p.add_argument("src")
    p.add_argument("--dest", required=True)
    p = sub.add_parser("restore")
    p.add_argument("backup")
    p.add_argument("src")
    p = sub.add_parser("removed-rules")
    p.add_argument("diff")
    p = sub.add_parser("evidence")
    p.add_argument("lessons")
    p.add_argument("--data", required=True)
    p = sub.add_parser("hook")
    p.add_argument("--harness", required=True, choices=["hermes", "claude", "codex"])
    p.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.command == "backup":
        return cmd_backup(args.src, args.dest)
    if args.command == "restore":
        return cmd_restore(args.backup, args.src)
    if args.command == "evidence":
        return cmd_evidence(args.lessons, args.data)
    if args.command == "hook":
        return cmd_hook(args.harness, args.worker)
    return cmd_removed_rules(args.diff)


if __name__ == "__main__":
    sys.exit(main())
