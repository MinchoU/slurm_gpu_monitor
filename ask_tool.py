#!/usr/bin/env python3
"""Read-only cluster command runner for the dashboard's "Ask Claude" panel.

Claude (headless `claude -p`) may run ONLY this script via Bash:

    python3 ask_tool.py <cluster> <command> [args...]

It runs one whitelisted, read-only Slurm/shell command on that cluster's live
login host and prints the output. Every argument is shell-quoted for the remote
side, so nothing can be chained or substituted remotely. Hosts come from the
GPUMON_ASK_HOSTS env var the server sets: {"<cluster>": {"host": h, "stdin": bool}}.
"""
import json
import os
import shlex
import subprocess
import sys

# command -> allowed first argument (None = any)
ALLOWED = {
    "squeue": None, "sinfo": None, "sprio": None, "sshare": None, "sacct": None,
    "sstat": None,
    "scontrol": {"show"},
    "sacctmgr": {"show", "list"},
    # read-only file peeks (job logs/scripts in my home)
    "tail": None, "head": None, "ls": None, "cat": None, "wc": None,
    "id": None, "hostname": None, "date": None, "uptime": None, "nproc": None, "df": None,
}
MAX_OUT = 20000

SSH_OPTS = ["-o", "PermitLocalCommand=no", "-o", "ForwardX11=no", "-o", "BatchMode=yes",
            "-o", "ConnectTimeout=10"]
if sys.platform != "win32":
    SSH_OPTS += ["-o", "ControlMaster=auto", "-o", "ControlPath=/tmp/gpumon-ssh-%r@%h:%p",
                 "-o", "ControlPersist=600"]


def quote(a):
    # keep ~/ expandable on the remote side, quote everything else
    if a.startswith("~/"):
        return "~/" + shlex.quote(a[2:])
    return shlex.quote(a)


def main():
    hosts = json.loads(os.environ.get("GPUMON_ASK_HOSTS") or "{}")
    if len(sys.argv) < 3:
        print(f"usage: ask_tool.py <cluster> <command> [args...]\nclusters: {', '.join(hosts)}\n"
              f"commands: {', '.join(ALLOWED)}")
        return 2
    cluster, cmd, args = sys.argv[1], sys.argv[2], sys.argv[3:]
    if cluster not in hosts:
        print(f"알 수 없는 클러스터 {cluster!r}. 가능: {', '.join(hosts)}")
        return 2
    if cmd not in ALLOWED:
        print(f"허용되지 않은 명령 {cmd!r} (읽기 전용만 가능: {', '.join(ALLOWED)})")
        return 2
    first = ALLOWED[cmd]
    if first is not None and (not args or args[0] not in first):
        print(f"{cmd}는 {'/'.join(sorted(first))} 하위 명령만 허용됩니다")
        return 2
    if cmd == "scontrol" and any(a.startswith(("update", "hold", "release", "requeue")) for a in args):
        print("scontrol 변경 명령은 허용되지 않습니다")
        return 2
    h = hosts[cluster]
    remote = " ".join([cmd] + [quote(a) for a in args]) + " 2>&1"
    if h.get("stdin"):  # hosts that only take commands on stdin (node200) / forced login shells
        argv = ["ssh"] + SSH_OPTS + ["-o", "RemoteCommand=none", "-o", "RequestTTY=no", "-T", h["host"]]
        stdin = (remote + "\n").encode()
    else:
        argv = ["ssh"] + SSH_OPTS + [h["host"], remote]
        stdin = None
    try:
        p = subprocess.run(argv, input=stdin, capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        print("시간 초과 (60s)")
        return 1
    out = p.stdout.decode("utf-8", "replace")
    err = "\n".join(ln for ln in p.stderr.decode("utf-8", "replace").splitlines()
                    if "xhost" not in ln and "X11" not in ln)
    text = (out + ("\n" + err if err.strip() else "")).strip()
    if len(text) > MAX_OUT:
        text = text[:MAX_OUT] + f"\n… (출력 {len(text)}자 중 {MAX_OUT}자만 표시 — 필터를 좁히세요)"
    print(text or "(출력 없음)")
    return p.returncode


if __name__ == "__main__":
    raise SystemExit(main())
