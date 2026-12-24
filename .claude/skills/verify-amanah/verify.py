"""Launch, check, drive and stop Amanah for one verification run.

uv run python .claude/skills/verify-amanah/verify.py launch            -> prints the run id
uv run python .claude/skills/verify-amanah/verify.py doctor <run-id>
uv run python .claude/skills/verify-amanah/verify.py get <run-id> health health
uv run python .claude/skills/verify-amanah/verify.py cleanup <run-id>

uv run python .claude/skills/verify-amanah/verify.py give <run-id>
uv run python .claude/skills/verify-amanah/verify.py stats <run-id>

uv run python .claude/skills/verify-amanah/verify.py launch-whatsapp   -> prints the run id
uv run python .claude/skills/verify-amanah/verify.py whatsapp <run-id>

Each run lives in .verify/<run-id>/: server.json (pid, port), server.log and the evidence.
Cleanup stops only the server this run started and leaves the folder in place.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app.give.router import GENERAL_FALLBACK
from app.shared.config import Settings
from app.shared.db import is_local_database

ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = Path(__file__).resolve().parent
VERIFY_DIR = ROOT / ".verify"
# Start up builds the pipeline's indexes in the lifespan, which takes 16 s or more.
READY_TIMEOUT_S = 180.0
CARD_TIMEOUT_S = 60.0
FOOTER_DATE = re.compile(r"\bon \d{1,2} [A-Z][a-z]+ \d{4}\b")
# A made up number in the 555-01xx range that is never assigned.
SENDER = "15550100123"
APPEAL = (
    "Please help my neighbour, her son needs an operation next month and the family cannot pay."
    " Every pound helps, send what you can to her account today."
)


def run_dir(run_id: str) -> Path:
    return VERIFY_DIR / run_id


def server_info(run_id: str) -> dict[str, int]:
    return json.loads((run_dir(run_id) / "server.json").read_text(encoding="utf-8"))


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def fetch(port: int, path: str) -> tuple[int, str]:
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


DATABASE_REFUSED = (
    "Not started: DATABASE_URL names a database that is not on this machine (E51), so this run "
    "would save real check results and count real give taps. Unset DATABASE_URL, or point it "
    "at a local Postgres on localhost, 127.0.0.1 or ::1, then launch again."
)


def launch_settings() -> Settings:
    """The settings the app will read: .env in the repo root, then the environment."""
    return Settings(_env_file=ROOT / ".env")


def database_refusal(settings: Settings) -> str | None:
    """Why a run must not start, or None. Uses the same local rule as the tests (E51)."""
    url = settings.database_url.get_secret_value()
    return None if not url or is_local_database(url) else DATABASE_REFUSED


def launch() -> int:
    return start_server(
        lambda folder, port: [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            # The deploy's own flag (.replit, E55, E57): no client addresses in server.log.
            "--no-access-log",
        ],
        READY_TIMEOUT_S,
    )


def launch_whatsapp() -> int:
    """The real webhook and worker, with a fake Twilio and an in-memory job table."""
    return start_server(
        lambda folder, port: [
            sys.executable,
            str(SKILL_DIR / "whatsapp_app.py"),
            str(folder),
            str(port),
        ],
        READY_TIMEOUT_S,
    )


def start_server(command: Callable[[Path, int], list[str]], ready_timeout_s: float) -> int:
    refusal = database_refusal(launch_settings())
    if refusal is not None:
        sys.stderr.write(refusal + "\n")
        return 2
    run_id = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    folder = run_dir(run_id)
    folder.mkdir(parents=True, exist_ok=True)
    port = free_port()
    # The server keeps its own copy of the log handle, so this one closes once it has started.
    with (folder / "server.log").open("w", encoding="utf-8") as log:
        server = subprocess.Popen(
            command(folder, port), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT
        )
    (folder / "server.json").write_text(json.dumps({"pid": server.pid, "port": port}), "utf-8")
    deadline = time.monotonic() + ready_timeout_s
    while time.monotonic() < deadline:
        if server.poll() is not None:
            sys.stderr.write(
                f"server exited with {server.returncode}; see {folder / 'server.log'}\n"
            )
            return 1
        try:
            if fetch(port, "/health")[0] == 200:
                sys.stdout.write(f"{run_id}\n")
                return 0
        except OSError:
            pass
        time.sleep(0.3)
    sys.stderr.write(f"server not ready after {ready_timeout_s:.0f} s; run cleanup {run_id}\n")
    return 1


def doctor(run_id: str) -> int:
    port = server_info(run_id)["port"]
    try:
        status, body = fetch(port, "/health")
    except OSError as error:
        sys.stdout.write(f"DOWN: http://127.0.0.1:{port}/health refused ({error})\n")
        return 1
    healthy = status == 200 and json.loads(body).get("status") == "ok"
    sys.stdout.write(f"{'UP' if healthy else 'UNHEALTHY'}: /health {status} {body}\n")
    return 0 if healthy else 1


def get(run_id: str, path: str, name: str) -> int:
    """Request a page the way a browser would and save its status and body as evidence.

    The path may omit its leading slash, because Git Bash rewrites "/health" into a file path.
    """
    port = server_info(run_id)["port"]
    path = "/" + path.lstrip("/")
    status, body = fetch(port, path)
    evidence = {
        "path": path,
        "status": status,
        "body": body,
        "saved_at": datetime.now(UTC).isoformat(),
    }
    target = run_dir(run_id) / f"{name}.json"
    target.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    sys.stdout.write(f"{status} {path} -> {target.relative_to(ROOT)}\n")
    return 0 if status < 400 else 1


def twilio_signature(auth_token: str, url: str, form: dict[str, str]) -> str:
    """Twilio's webhook signature: HMAC-SHA1 over the URL and the sorted fields, base64.

    Written out here because only app/intake/whatsapp.py may import twilio; the app's own
    RequestValidator is what checks it, so a wrong signature here fails the first step.
    """
    signed = url + "".join(key + form[key] for key in sorted(form))
    digest = hmac.new(auth_token.encode(), signed.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def post_whatsapp(port: int, form: dict[str, str], signature: str) -> tuple[int, str]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/whatsapp",
        data=urllib.parse.urlencode(form).encode(),
        headers={
            "content-type": "application/x-www-form-urlencoded",
            "x-twilio-signature": signature,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


def read_jsonl(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def ends_somewhere_safe(card: str) -> bool:
    """What every WhatsApp result promises: a give link to an https page, then a dated footer."""
    blocks = card.split("\n\n")
    give = [block for block in blocks if block.startswith("Give") and ": https://" in block]
    return bool(give) and bool(FOOTER_DATE.search(blocks[-1]))


def whatsapp_form(body: str, media: int = 0) -> dict[str, str]:
    form = {
        "MessageSid": "SM" + secrets.token_hex(16),
        "From": f"whatsapp:+{SENDER}",
        "WaId": SENDER,
        "Body": body,
        "NumMedia": str(media),
    }
    for i in range(media):
        form[f"MediaUrl{i}"] = f"https://api.twilio.com/2010-04-01/media/{i}"
        form[f"MediaContentType{i}"] = "image/png"
    return form


def whatsapp(run_id: str) -> int:
    """Drive the webhook as Twilio does and save the transcript as evidence.

    Six steps: a text appeal gets "Checking..." and then a card that ends with a give link and
    a dated footer; the same message again gets an empty answer and no second job or card; four
    screenshots get the 3 image cap reply and no job; a screenshot Twilio cannot serve gets the
    "could not open" reply with a give link and the job ends failed (E30); a bad signature gets
    403 and no job; no log line holds the sender's number.
    """
    folder = run_dir(run_id)
    port = server_info(run_id)["port"]
    run_secrets = json.loads((folder / "whatsapp.json").read_text(encoding="utf-8"))
    token, account_sid = run_secrets["auth_token"], run_secrets["account_sid"]
    url = f"http://127.0.0.1:{port}/whatsapp"
    jobs_file, sent_file = folder / "jobs.jsonl", folder / "sent.jsonl"
    steps: list[dict[str, object]] = []

    def saved_job(sid: str) -> bool:
        return any(job.get("message_sid") == sid for job in read_jsonl(jobs_file))

    def replies_to(sender: str) -> list[str]:
        return [str(m["body"]) for m in read_jsonl(sent_file) if m.get("to") == sender]

    def wait_for_replies(sender: str, count: int) -> list[str]:
        deadline = time.monotonic() + CARD_TIMEOUT_S
        while len(replies := replies_to(sender)) < count and time.monotonic() < deadline:
            time.sleep(0.5)
        return replies

    appeal = whatsapp_form(APPEAL)
    status, reply = post_whatsapp(port, appeal, twilio_signature(token, url, appeal))
    cards = wait_for_replies(appeal["From"], 1)
    steps.append(
        {
            "step": "a text appeal gets Checking..., then a card ending in a give link and a date",
            "status": status,
            "first_reply": reply,
            "card": cards[0] if cards else None,
            "passed": status == 200
            and "Checking this appeal now" in reply
            and len(cards) == 1
            and ends_somewhere_safe(cards[0]),
        }
    )

    jobs_before = len([job for job in read_jsonl(jobs_file) if "message_sid" in job])
    status, reply = post_whatsapp(port, appeal, twilio_signature(token, url, appeal))
    time.sleep(3)
    jobs_after = len([job for job in read_jsonl(jobs_file) if "message_sid" in job])
    steps.append(
        {
            "step": "the same MessageSid again gets an empty answer and no second job or card",
            "status": status,
            "first_reply": reply,
            "cards": len(replies_to(appeal["From"])),
            "passed": status == 200
            and reply.endswith("<Response/>")
            and jobs_after == jobs_before
            and len(replies_to(appeal["From"])) == 1,
        }
    )

    many = whatsapp_form("", media=4)
    status, reply = post_whatsapp(port, many, twilio_signature(token, url, many))
    steps.append(
        {
            "step": "four screenshots get the 3 image cap reply and no job",
            "status": status,
            "first_reply": reply,
            "job_saved": saved_job(many["MessageSid"]),
            "passed": "Add up to 3 screenshots" in reply and not saved_job(many["MessageSid"]),
        }
    )

    unreadable = whatsapp_form("", media=1) | {
        "From": "whatsapp:+15550100124",
        "WaId": "15550100124",
        "MediaUrl0": (
            f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages/"
            f"MM{secrets.token_hex(16)}/Media/ME{secrets.token_hex(16)}"
        ),
    }
    status, reply = post_whatsapp(port, unreadable, twilio_signature(token, url, unreadable))
    answers = wait_for_replies(unreadable["From"], 1)
    finished = [
        job
        for job in read_jsonl(jobs_file)
        if "status" in job
        and any(
            saved.get("id") == job["id"] and saved.get("message_sid") == unreadable["MessageSid"]
            for saved in read_jsonl(jobs_file)
        )
    ]
    steps.append(
        {
            "step": "a screenshot that cannot be opened gets the could not open reply and fails",
            "status": status,
            "first_reply": reply,
            "answer": answers[0] if answers else None,
            "job_finished": finished,
            "passed": "Checking this appeal now" in reply
            and len(answers) == 1
            and "We could not open that screenshot" in answers[0]
            and "Give safely: https://" in answers[0]
            and [job["status"] for job in finished] == ["failed"],
        }
    )

    forged = whatsapp_form(APPEAL)
    status, reply = post_whatsapp(port, forged, "not-a-twilio-signature")
    steps.append(
        {
            "step": "a bad signature gets 403 and no job",
            "status": status,
            "job_saved": saved_job(forged["MessageSid"]),
            "passed": status == 403 and not saved_job(forged["MessageSid"]),
        }
    )

    log = (folder / "server.log").read_text(encoding="utf-8")
    leaks = [line for line in log.splitlines() if "1555010012" in line]
    steps.append(
        {
            "step": "no log line holds the sender's number",
            "log_lines": len(log.splitlines()),
            "lines_with_number": leaks,
            "passed": appeal["MessageSid"] in log and not leaks,
        }
    )

    target = folder / "whatsapp-transcript.json"
    target.write_text(json.dumps({"run_id": run_id, "steps": steps}, indent=2), "utf-8")
    for step in steps:
        sys.stdout.write(f"{'PASS' if step['passed'] else 'FAIL'}: {step['step']}\n")
    sys.stdout.write(f"transcript -> {target.relative_to(ROOT)}\n")
    return 0 if all(step["passed"] for step in steps) else 1


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def request_once(port: int, path: str, form: dict[str, str] | None = None) -> tuple[int, str, str]:
    """One request with no redirect followed: status, Location header and body."""
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(f"http://127.0.0.1:{port}{path}", data=data, timeout=60) as response:
            return response.status, response.headers.get("location", ""), response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.headers.get("location", ""), error.read().decode()


def give(run_id: str) -> int:
    """Give safely over HTTP, the doors a donor's browser uses, saved as give-safely.json.

    The example copy's card shows the headline, status label, give button and comparison in
    that order, and its button goes to /give/<id> (with a database) or straight to an https page
    (without one). /give and /result answer 404 to ids that are not random public ids. A random
    id nobody saved must get exactly 404 with a database, and exactly the general fallback
    without one, so a database error cannot pass as either. The give_taps count needs a
    database: see the feature file.
    """
    folder = run_dir(run_id)
    port = server_info(run_id)["port"]
    steps: list[dict[str, object]] = []

    status, _, card = request_once(port, "/check", {"example": "copy"})
    marks = ['id="card-headline"', 'class="status"', 'class="give"', 'class="proof"']
    places = [card.find(mark) for mark in marks]
    button = re.search(r'<div class="give">\s*<a class="button" href="([^"]+)"', card)
    href = button.group(1) if button else ""
    steps.append(
        {
            "step": "the copy card shows headline, label, give button, comparison, in that order",
            "status": status,
            "positions": dict(zip(marks, places, strict=True)),
            "give_href": href,
            "passed": status == 200
            and -1 not in places
            and places == sorted(places)
            and (href.startswith("https://") or bool(re.fullmatch(r"/give/[\w-]{16}", href))),
        }
    )

    for path in ("/give/1", "/result/1", "/result/abc"):
        status, location, _ = request_once(port, path)
        steps.append(
            {
                "step": f"{path} is not a public id and gets 404",
                "status": status,
                "location": location,
                "passed": status == 404 and not location,
            }
        )

    unknown = "/give/" + secrets.token_urlsafe(12)
    status, location, _ = request_once(port, unknown)
    if launch_settings().database_url.get_secret_value():
        step, passed = "a random id nobody saved gets 404", status == 404 and not location
    else:
        step = "with no database, a random id goes to the general fallback"
        passed = status == 302 and location == GENERAL_FALLBACK.url
    steps.append(
        {"step": step, "path": unknown, "status": status, "location": location, "passed": passed}
    )

    target = folder / "give-safely.json"
    target.write_text(json.dumps({"run_id": run_id, "steps": steps}, indent=2), "utf-8")
    for step in steps:
        sys.stdout.write(f"{'PASS' if step['passed'] else 'FAIL'}: {step['step']}\n")
    sys.stdout.write(f"evidence -> {target.relative_to(ROOT)}\n")
    return 0 if all(step["passed"] for step in steps) else 1


def read_page(port: int, path: str) -> tuple[int, dict[str, str], str]:
    """A GET the way a browser makes it: status, headers (lower case names) and body."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=60) as response:
            headers = {name.lower(): value for name, value in response.headers.items()}
            return response.status, headers, response.read().decode()
    except urllib.error.HTTPError as error:
        headers = {name.lower(): value for name, value in error.headers.items()}
        return error.code, headers, error.read().decode()


STATS_LINK = re.compile(r'<a href="/stats"( aria-current="page")?>Stats</a>')
# "1 appeal checked." or "1,234 appeals checked.": the headline when there are counts.
STATS_COUNT = re.compile(r"[\d,]+ appeals? checked\.")


def stats_state_passed(page: str, has_database: bool) -> bool:
    """The one state /stats must show in this setup, so a database error cannot pass as another.

    With a database: a count or "No appeals checked yet.", never the unavailable state. Without
    one: exactly the unavailable state.
    """
    unavailable = "Counts are not available right now." in page and "Checking still works." in page
    if not has_database:
        return unavailable
    counts = STATS_COUNT.search(page) is not None or "No appeals checked yet." in page
    return counts and not unavailable


def stats(run_id: str) -> int:
    """The stats page over HTTP, saved as stats.json.

    /stats answers 200 with the Stats nav link marked aria-current, and the home page does not
    mark it. With no database the page must say "Counts are not available right now." and
    "Checking still works."; with one it must show a count or "No appeals checked yet.", never
    the unavailable state, so a database error cannot pass. The page is cached for 60 s.
    """
    folder = run_dir(run_id)
    port = server_info(run_id)["port"]
    steps: list[dict[str, object]] = []

    status, headers, page = read_page(port, "/stats")
    link = STATS_LINK.search(page)
    steps.append(
        {
            "step": "/stats answers 200 with the Stats nav link marked aria-current",
            "status": status,
            "nav_link": link.group(0) if link else "",
            "passed": status == 200 and link is not None and link.group(1) is not None,
        }
    )
    cache = headers.get("cache-control", "")
    steps.append(
        {
            "step": "/stats is cached for 60 seconds",
            "cache_control": cache,
            "passed": cache == "public, max-age=60",
        }
    )
    has_database = bool(launch_settings().database_url.get_secret_value())
    if has_database:
        step = "with a database, /stats shows counts, not the unavailable state"
    else:
        step = 'with no database, /stats says counts are not available and "Checking still works."'
    steps.append({"step": step, "passed": stats_state_passed(page, has_database)})
    steps.append(
        {
            "step": "/stats links back to the check",
            "passed": '<a class="button" href="/#check">Check an appeal' in page,
        }
    )

    status, _, home = read_page(port, "/")
    link = STATS_LINK.search(home)
    steps.append(
        {
            "step": "the home page links to /stats without marking it current",
            "status": status,
            "nav_link": link.group(0) if link else "",
            "passed": status == 200 and link is not None and link.group(1) is None,
        }
    )

    target = folder / "stats.json"
    target.write_text(json.dumps({"run_id": run_id, "steps": steps}, indent=2), "utf-8")
    for step in steps:
        sys.stdout.write(f"{'PASS' if step['passed'] else 'FAIL'}: {step['step']}\n")
    sys.stdout.write(f"evidence -> {target.relative_to(ROOT)}\n")
    return 0 if all(step["passed"] for step in steps) else 1


def cleanup(run_id: str) -> int:
    info = server_info(run_id)
    kept = run_dir(run_id).relative_to(ROOT)
    try:
        fetch(info["port"], "/health")
    except OSError:
        sys.stdout.write(f"server {info['pid']} not running; nothing killed; evidence in {kept}\n")
        return 0
    os.kill(info["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            fetch(info["port"], "/health")
        except OSError:
            sys.stdout.write(f"stopped server {info['pid']}; evidence kept in {kept}\n")
            return 0
        time.sleep(0.3)
    sys.stderr.write(f"server {info['pid']} still answers on port {info['port']}\n")
    return 1


def main(argv: list[str]) -> int:
    match argv:
        case ["launch"]:
            return launch()
        case ["launch-whatsapp"]:
            return launch_whatsapp()
        case ["whatsapp", run_id]:
            return whatsapp(run_id)
        case ["give", run_id]:
            return give(run_id)
        case ["stats", run_id]:
            return stats(run_id)
        case ["doctor", run_id]:
            return doctor(run_id)
        case ["get", run_id, path, name]:
            return get(run_id, path, name)
        case ["cleanup", run_id]:
            return cleanup(run_id)
        case _:
            sys.stderr.write(__doc__ or "")
            return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
