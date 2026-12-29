"""Install as a root-owned systemd oneshot on the production host."""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import urlopen

REPO = "devriez/telegram-chat-librarian"
REMOTE = f"https://github.com/{REPO}.git"
WORKFLOW = 465840018
BASE = Path("/opt/projects/chat-bot")
STATE = Path("/var/lib/chat-deploy")
CONFIG = "compose.vps.yaml"
CONFIG_HASH = "3c6cb0ce4b092e0c0d7c754b565776a31cf874f4ee674eda9e7e2206d293991b"
PROJECT = "telegram-chat-production"
MODELS = ("minilm", "redactor")
MODEL_FILES = (
    ".dockerignore",
    "docker/Dockerfile.redactor",
    "requirements/requirements-redaction.txt",
    "src/__init__.py",
    "src/librarian/__init__.py",
    "src/librarian/privacy/__init__.py",
    "src/librarian/embeddings/__init__.py",
    "src/librarian/embeddings/minilm.py",
    "src/librarian/model_socket.py",
    "src/librarian/privacy/local_redactor.py",
    "src/librarian/privacy/nym_small.py",
    "src/librarian/privacy/redaction.py",
    "src/librarian/privacy/redaction_rules.py",
    "src/librarian/settings.py",
)


def run(*args, timeout=120):
    return (
        subprocess.run(
            args, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout
        )
        .stdout.decode(errors="replace")
        .strip()
    )


def head():
    sha = run("git", "ls-remote", "--exit-code", REMOTE, "refs/heads/main").split()[0]
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Invalid SHA")
    return sha


def api(path):
    with urlopen(f"https://api.github.com/repos/{REPO}/actions/{path}", timeout=20) as res:
        return json.load(res)


def approved(sha):
    runs = api(f"workflows/{WORKFLOW}/runs?branch=main&event=push&head_sha={sha}&per_page=1")[
        "workflow_runs"
    ]
    if not runs:
        return False
    r = runs[0]
    if not (
        r["head_sha"] == sha
        and r["head_branch"] == "main"
        and r["event"] == "push"
        and r["workflow_id"] == WORKFLOW
        and r["head_repository"]["full_name"] == REPO
        and r["status"] == "completed"
        and r["conclusion"] == "success"
    ):
        return False
    result = api(f"runs/{r['id']}/jobs?filter=latest&per_page=100")
    jobs = result["jobs"]
    return (
        len(jobs) == result["total_count"]
        and {"Python checks", "Bot image and PostgreSQL"} <= {j["name"] for j in jobs}
        and all(j["head_sha"] == sha and j["conclusion"] == "success" for j in jobs)
    )


def save(name, value):
    tmp = STATE / (name + ".tmp")
    tmp.write_text(value)
    tmp.replace(STATE / name)


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Invalid input")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def models(root):
    return "".join(digest(root / f) for f in MODEL_FILES)


def compose(*args):
    return run(
        "docker",
        "compose",
        "--project-directory",
        BASE,
        "--env-file",
        BASE / ".env.vps",
        "-f",
        STATE / CONFIG,
        "--profile",
        "live",
        *args,
        timeout=240,
    )


def ready():
    for _ in range(45):
        cid = compose("ps", "-q", "bot")
        if cid:
            logs = run("docker", "logs", "--tail", "150", cid)
            if "Waiting for Telegram messages from group " in logs:
                time.sleep(5)
                return (
                    run("docker", "inspect", "-f", "{{.State.Running}} {{.RestartCount}}", cid)
                    == "true 0"
                )
        time.sleep(2)
    return False


def activate(images):
    for service, image in images.items():
        run("docker", "tag", image, f"{PROJECT}-{service}:latest")
    if "minilm" in images:
        compose(
            "up",
            "-d",
            "--no-build",
            "--pull",
            "never",
            "--no-deps",
            "--wait",
            "--wait-timeout",
            "150",
            *MODELS,
        )
    compose("up", "-d", "--force-recreate", "--no-build", "--pull", "never", "--no-deps", "bot")
    if not ready():
        raise RuntimeError("Startup failed")


def restore(images):
    # Older MiniLM images use a different module command.
    previous = STATE / "previous-compose.yaml"
    if previous.exists():
        save(CONFIG, previous.read_text())
    activate(images)


def switch(sha, new, old, config):
    save("previous-compose.yaml", (STATE / CONFIG).read_text())
    save("pending", json.dumps(old))
    try:
        save(CONFIG, config)
        activate(new)
        save("current", sha)
    except Exception:
        save("failed", sha)
        restore(old)
        print("Previous images restored", flush=True)
        (STATE / "pending").unlink()
        raise
    (STATE / "pending").unlink()
    print("Deployed", sha, flush=True)


def deploy():
    if (STATE / "pending").exists():
        restore(json.loads((STATE / "pending").read_text()))
        (STATE / "pending").unlink()
        (STATE / "current").unlink(missing_ok=True)
        raise RuntimeError("Recovered interrupted deployment")
    sha = head()
    if any(
        (STATE / key).exists() and (STATE / key).read_text() == sha for key in ("current", "failed")
    ):
        return
    if not approved(sha):
        print("Waiting for successful CI", sha)
        return
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        run("git", "clone", "--depth=1", "--single-branch", "--branch=main", REMOTE, root)
        if run("git", "-C", root, "rev-parse", "HEAD") != sha:
            return
        if digest(root / CONFIG) != CONFIG_HASH or digest(BASE / CONFIG) != CONFIG_HASH:
            raise RuntimeError("Compose change requires review")
        if not (STATE / CONFIG).exists():
            save(CONFIG, (root / CONFIG).read_text())
        model_hash = models(root)
        # A previous checkout can use the old layout. Rebuild when no digest is recorded.
        previous = (STATE / "models").read_text() if (STATE / "models").exists() else None
        new = {"bot": "chat-deploy-bot:candidate"}
        run(
            "docker", "build", "-f", root / "docker/Dockerfile", "-t", new["bot"], root, timeout=600
        )
        run(
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--entrypoint=python",
            new["bot"],
            "-c",
            "import psycopg, src.librarian.telegram.telegram_collect, src.librarian.embeddings.telegram_embed_worker, src.librarian.answers.universal_agent",
        )
        if model_hash != previous:
            run(
                "docker",
                "build",
                "-f",
                root / "docker/Dockerfile.redactor",
                "-t",
                "chat-deploy-model:candidate",
                root,
                timeout=900,
            )
            new.update(dict.fromkeys(MODELS, "chat-deploy-model:candidate"))
        old = {}
        for service in new:
            cid = compose("ps", "-q", service)
            tag = f"chat-deploy-{service}:previous"
            run("docker", "tag", run("docker", "inspect", "-f", "{{.Image}}", cid), tag)
            old[service] = tag
        if approved(sha) and head() == sha:
            switch(sha, new, old, (root / CONFIG).read_text())
            save("models", model_hash)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--check"]:
            revision = head()
            print(revision, "CI approved:", approved(revision))
        else:
            deploy()
    except Exception as error:
        print(
            "Deployment failed:",
            type(error).__name__,
            str(error) if type(error) is RuntimeError else "",
            flush=True,
        )
        sys.exit(1)
