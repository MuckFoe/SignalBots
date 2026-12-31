"""The page reader on the bots VM (spec 015): its own compose project beside the bots.

    python deploy_page_reader.py install        # upload, make a token if there is none, build, start
    python deploy_page_reader.py status         # read-only: container, health, last log lines
    python deploy_page_reader.py seed LEDGER    # copy a loads.json (e.g. the Mac mini's) in, so the caps count it
    python deploy_page_reader.py read URL [MONTHS [FROM]]   # one load through the reader (it keeps its caps)

The token is made on the VM and never printed. The bots reach the reader at
http://host.docker.internal:8765 or through the host's 127.0.0.1 port; see macmini/page-reader/README.md.
"""

import base64
import json
import os
import sys

import paramiko

from ssh_config import HOST, PASSWORD, SU, USER

LOCAL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "macmini", "page-reader")
REMOTE = "/home/signalbot/page-reader"
FILES = {"Dockerfile": "Dockerfile", "docker-compose.vm.yml": "docker-compose.yml",
         "requirements.txt": "requirements.txt", "reader.py": "reader.py"}
READER_UID = 1000  # the image's user "reader"


def run(ssh: paramiko.SSHClient, command: str, timeout: int = 180) -> tuple[int, str]:
    stdin, stdout, stderr = ssh.exec_command(command, get_pty=True)
    stdout.channel.settimeout(timeout)
    out = stdout.read().decode("utf-8", errors="replace")
    return stdout.channel.recv_exit_status(), out.replace("Password: ", "")


def root(command: str) -> str:
    return SU + "'" + command.replace("'", "'\"'\"'") + "'"


def connect() -> paramiko.SSHClient:
    ssh = paramiko.SSHClient()
    ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    ssh.connect(HOST, username=USER, password=PASSWORD, timeout=20)
    return ssh


def install(ssh: paramiko.SSHClient) -> int:
    run(ssh, f"mkdir -p {REMOTE}")
    sftp = ssh.open_sftp()
    for local, remote in FILES.items():
        sftp.put(os.path.join(LOCAL, local), f"{REMOTE}/{remote}")
    sftp.close()
    code, out = run(ssh, root(
        f"cd {REMOTE} && if [ ! -s token ]; then (umask 077 && openssl rand -hex 32 > token) && echo token made; "
        f"fi && chown {READER_UID}:{READER_UID} token && chmod 400 token"))
    print(out.strip())
    if code:
        return code
    code, out = run(ssh, root(f"cd {REMOTE} && docker compose build"), timeout=1800)
    print(out[-3000:])
    if code:
        return code
    code, out = run(ssh, root(f"cd {REMOTE} && docker compose up -d"), timeout=300)
    print(out[-1500:])
    return code or status(ssh)


def status(ssh: paramiko.SSHClient) -> int:
    for title, command in (
        ("container", "docker ps --filter name=page-reader --format '{{.Names}} {{.Status}}'"),
        ("health", "curl -s -m 5 http://127.0.0.1:8765/health"),
        ("chrome", "docker exec page-reader google-chrome --version"),
        ("logs", "docker logs page-reader --tail 15"),
    ):
        code, out = run(ssh, root(command))
        print(f"=== {title} (exit {code}) ===\n{out.strip()}\n")
    return 0


def _in_container(ssh: paramiko.SSHClient, script: str, timeout: int = 300) -> tuple[int, str]:
    encoded = base64.b64encode(script.encode()).decode()
    return run(ssh, root(f"docker exec page-reader python -c \"import base64; exec(base64.b64decode('{encoded}'))\""),
               timeout=timeout)


def seed(ssh: paramiko.SSHClient, path: str) -> int:
    """Writes the given ledger into the reader's volume, so loads made elsewhere count for its caps."""
    ledger = json.load(open(path))
    script = (
        "import json, pathlib\n"
        "p = pathlib.Path.home() / 'page-reader' / 'loads.json'\n"
        "p.parent.mkdir(parents=True, exist_ok=True)\n"
        f"p.write_text(json.dumps({json.dumps(ledger)}, indent=1))\n"
        "print('ledger', p, sum(len(v) for v in json.loads(p.read_text()).values()), 'loads')\n"
    )
    code, out = _in_container(ssh, script)
    print(out.strip())
    return code


def read(ssh: paramiko.SSHClient, url: str, months: int = 0, start: str | None = None) -> int:
    """One /read from inside the container; prints outcome, refusals, seconds and a calendar summary."""
    body = {"url": url, "timeout": 25, "wait_for": ["Deine Daten sind verfügbar", "kein Check-in möglich",
                                                     "Mindestaufenthalt", "nicht verfügbar"]}
    if months:
        body["calendar_months"] = months
        if start:
            body["calendar_from"] = start
    script = (
        "import json, re, urllib.request, urllib.error\n"
        "token = open('/run/page-reader-token').read().strip()\n"
        f"req = urllib.request.Request('http://127.0.0.1:8765/read', {json.dumps(body).encode()!r},"
        " {'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'}, method='POST')\n"
        "try:\n"
        "    a = json.load(urllib.request.urlopen(req, timeout=200))\n"
        "except urllib.error.HTTPError as e:\n"
        "    print('HTTP', e.code, e.read().decode()[:300]); raise SystemExit(1)\n"
        "c = a.get('calendar') or []\n"
        "print('outcome', a['outcome'], 'refused', a['refused_requests'], 'seconds', a['seconds'], 'chars', len(a['text']))\n"
        "print('wording', re.findall(r'Der aktuelle Preis[^\\n]*|Deine Daten sind verfügbar|kein Check-in[^\\n]{0,30}', a['text'])[:3])\n"
        "print('calendar', len(c), c[0]['date'] if c else None, c[-1]['date'] if c else None)\n"
        "import pathlib; pathlib.Path('/data/last-read.json').write_text(json.dumps(a))\n"
    )
    code, out = _in_container(ssh, script)
    print(out.strip())
    return code


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in ("install", "status", "seed", "read"):
        print(__doc__)
        return 2
    ssh = connect()
    try:
        command = sys.argv[1]
        if command == "install":
            return install(ssh)
        if command == "status":
            return status(ssh)
        if command == "seed":
            return seed(ssh, sys.argv[2])
        months = int(sys.argv[3]) if len(sys.argv) > 3 else 0
        return read(ssh, sys.argv[2], months, sys.argv[4] if len(sys.argv) > 4 else None)
    finally:
        ssh.close()


if __name__ == "__main__":
    sys.exit(main())
