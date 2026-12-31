"""Repository guards: Dependabot's config and the secret scan (gitleaks).

The gitleaks rules are Go regular expressions; the ones here use only syntax
Python reads the same way, so the tests check what they catch and what they
leave alone without running gitleaks itself (CI does that)."""
import base64
import re
import secrets
import tomllib
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parent.parent
GITLEAKS = tomllib.loads((REPO / ".gitleaks.toml").read_text())
RULES = {rule["id"]: rule for rule in GITLEAKS["rules"]}


def finds(rule_id, text):
    rule = RULES[rule_id]
    allow = [re.compile(r) for a in rule.get("allowlists", []) for r in a["regexes"]]
    return [m.group(0) for m in re.finditer(rule["regex"], text)
            if not any(a.search(m.group(0)) for a in allow)]


def test_gitleaks_keeps_the_built_in_rules():
    assert GITLEAKS["extend"]["useDefault"] is True


# The realistic samples are random and assembled at run time, so this file never
# holds a string the secret scan would flag.
HOST = "beta-bridge.simplefin" + ".org"


def env(name, value):
    return f"{name}{'='}{value}"


def test_simplefin_access_urls_are_caught_but_test_ones_are_not():
    upper = f"HTTPS://{secrets.token_hex(12)}:{secrets.token_hex(32)}@{HOST.upper()}/simplefin"
    assert finds("simplefin-access-url", upper) == [upper]
    real = f"https://{secrets.token_hex(12)}:{secrets.token_hex(32)}@{HOST}/simplefin"
    assert finds("simplefin-access-url", f'url = "{real}"') == [real]
    for made_up in ("https://u:p@bridge.simplefin.org/simplefin",
                    "https://test-user:test-password@bridge.simplefin.org/simplefin",
                    "https://bridge.simplefin.org/simplefin/claim/test-token"):
        assert finds("simplefin-access-url", made_up) == []


def test_env_secrets_are_caught_but_placeholders_and_code_are_not():
    fernet = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()
    leaky = "\n".join([env("SECRET_KEY", secrets.token_urlsafe(32)),
                       env("ENCRYPTION_KEY", fernet),
                       env("AUTH_PASSWORD", f"'{secrets.token_urlsafe(14)}'")])
    assert len(finds("lantern-env-secret", leaky)) == 3
    # .env doubles every $, and passwords can hold punctuation or be all caps.
    for value in (f"Ab1$${secrets.token_hex(8)}", f"Pass:word{{{secrets.token_hex(6)}}}",
                  secrets.token_hex(10).upper().replace("_", "")):
        assert finds("lantern-env-secret", env("AUTH_PASSWORD", value)), value
    fine = ("SECRET_KEY=replace-with-a-long-random-string\n"
            "AUTH_PASSWORD=replace-with-a-strong-password\n"
            "ENCRYPTION_KEY=\n"
            "SECRET_KEY=$(openssl rand -hex 32)\n"
            "SECRET_KEY=secretref:secret-key\n"
            "SECRET_KEY=${SECRET_FROM_VAULT}\n"
            "print(f'AUTH_PASSWORD={hashed_value_here}')\n"
            "AUTH_PASSWORD='pbkdf2_sha256$600000$...'\n"
            "app.add_middleware(SessionMiddleware, secret_key=settings.secret_key)\n"
            "monkeypatch_env(AUTH_PASSWORD=SMOKE_PASSWORD)\n")
    assert finds("lantern-env-secret", fine) == []


def test_rules_load_in_gitleaks():
    """Each rule needs a keyword gitleaks finds in the text it targets
    (keywords are matched lowercase), and only RE2 syntax (no lookarounds)."""
    for rule in RULES.values():
        assert rule["keywords"], rule["id"]
        for keyword in rule["keywords"]:
            assert keyword == keyword.lower(), rule["id"]
            assert keyword in rule["regex"].lower(), (rule["id"], keyword)
        patterns = [rule["regex"]] + [r for a in rule.get("allowlists", []) for r in a["regexes"]]
        for pattern in patterns:
            assert not re.search(r"\(\?<?[=!]", pattern), pattern
            re.compile(pattern)


def test_all_tracked_text_passes_the_custom_rules():
    import subprocess
    files = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True).stdout.split()
    if not files:  # not a git checkout (e.g. an exported tree)
        files = [str(p.relative_to(REPO)) for p in REPO.rglob("*") if p.is_file()]
    for name in files:
        try:
            text = (REPO / name).read_text()
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        for rule_id in RULES:
            assert not finds(rule_id, text), (rule_id, name)


def test_env_example_and_docs_pass_the_scan():
    texts = [(REPO / ".env.example").read_text()]
    texts += [p.read_text() for p in (REPO / "docs").rglob("*.md")]
    texts.append((REPO / "README.md").read_text())
    for rule_id in RULES:
        assert not any(finds(rule_id, t) for t in texts), rule_id


def test_secret_scan_workflow_pins_the_action_and_scans_full_history():
    workflow = yaml.safe_load((REPO / ".github/workflows/secret-scan.yml").read_text())
    steps = workflow["jobs"]["gitleaks"]["steps"]
    assert steps[0]["with"]["fetch-depth"] == 0
    action = steps[1]["uses"]
    assert re.fullmatch(r"gitleaks/gitleaks-action@[0-9a-f]{40}", action), "pin the action to a commit"
    # PyYAML reads the bare key `on` as True.
    triggers = workflow.get("on", workflow.get(True))
    assert {"push", "pull_request", "schedule"} <= set(triggers)
    assert triggers["push"] == {"branches": ["main"]}  # PR branches scan once, via pull_request
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "read"}


def test_dependabot_covers_every_ecosystem_and_holds_back_the_known_majors():
    config = yaml.safe_load((REPO / ".github/dependabot.yml").read_text())
    assert config["version"] == 2
    updates = {u["package-ecosystem"]: u for u in config["updates"]}
    assert set(updates) == {"pip", "npm", "github-actions", "docker", "docker-compose"}

    def held(ecosystem):
        return {i["dependency-name"] for i in updates[ecosystem].get("ignore", [])}

    assert "numpy" in held("pip")                                  # ENG-13
    assert {"tailwindcss", "daisyui", "htmx.org", "date-fns"} <= held("npm")
    # Pip PRs must regenerate the lockfile, not raise floors in requirements.in.
    assert updates["pip"]["versioning-strategy"] == "lockfile-only"
    assert {"postgres", "redis"} <= held("docker-compose")
    assert "python" in held("docker")
    assert {"louislam/uptime-kuma", "amir20/dozzle", "tecnativa/docker-socket-proxy"} <= held("docker-compose")
