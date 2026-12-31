"""Conservative publication allowlist and credential scan; never prints matches."""
import argparse
import hashlib
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GOOGLE_BUTTON = "web/google-sign-in.png"
GOOGLE_BUTTON_SHA256 = "e0ae40808909fab9092b6ecbe7aa2d8e039ed62308fae7bf512c664c060befa2"
DEMO_GIF = "web/relay-demo.gif"
DEMO_GIF_SHA256 = "d61d7dfb16a4269092b9db2ac3b950ebf491eb7e0f3e6dc7bd33fae9782ac55c"
PREVIEW = "web/relay-preview.png"
PREVIEW_SHA256 = "0d4aa82c385170fbf30c04763db24272873e5198845e9996a4a3ed0bb7495ee3"
FONT = "web/fonts/schibsted-grotesk.woff2"  # SIL Open Font License, see web/fonts/OFL.txt
FONT_SHA256 = "c3d28e415a65f0111b8450ec71ee2873b772c9f308b434c6238e6c5475399f70"
ROOT_FILES = {"README.md", ".gitignore", ".env.example", "server.py", "run_live.py", "evals.py", "app.py", "requirements.txt", "vercel.json", ".vercelignore", "ruff.toml"}
DOCS = {"WORKFLOW.md", "EXTERNAL_SETUP.md", "SCALING.md", "EVALUATION.md", "VERIFICATION.md", "RETRIEVAL.md", "TICKETING.md", "RECOVERY.md", "GUIDE.md", "ARCHITECTURE.md"}
PATTERNS = {
    "Google API key": r"AIza[0-9A-Za-z_-]{30,}",
    "Stripe API key": r"\b(?:sk|rk)_(?:test|live)_[A-Za-z0-9]{12,}\b",
    "Google OAuth secret": r"\bGOCSPX-[A-Za-z0-9_-]{16,}\b",
    "PostgreSQL connection credentials": r"postgres(?:ql)?://[^\s/:@]+:[^\s/@]+@",
    "OpenAI key": r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}",
    "GitHub token": r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})",
    "AWS access key": r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    "private key": r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----",
    "personal filesystem path": r"/(?:Users|home)/[A-Za-z0-9_.-]+/",
}


def allowed(path):
    p = Path(path)
    if path in ROOT_FILES or path in {".github/workflows/ci.yml", ".github/workflows/recover.yml", GOOGLE_BUTTON, DEMO_GIF, FONT, PREVIEW, "web/fonts/OFL.txt"}:
        return True
    if path in {"integrations/zendesk/manifest.json", "integrations/zendesk/assets/sidebar.html",
                "integrations/zendesk/assets/sidebar.js", "integrations/zendesk/translations/en.json"}:
        return True
    if path == "tests/browser_regressions.cjs":
        return True
    if len(p.parts) == 3 and p.parts[:2] == ("web", "js") and p.suffix == ".js":
        return True
    if len(p.parts) == 3 and p.parts[:2] in {("supportops", "storage"), ("supportops", "connectors")} and p.suffix == ".py":
        return True
    if len(p.parts) != 2:
        return False
    directory, name = p.parts
    return ((directory in {"supportops", "tests", "scripts"} and p.suffix == ".py")
            or (directory == "docs" and name in DOCS)
            or (directory == "data" and name in {"accounts.json", "knowledge.json", "services.json", "evaluation_cases.json", "retrieval_cases.json", "groundedness_cases.json", "injection_dev.json", "injection_heldout.json"})
            or (directory == "web" and name in {"index.html", "styles.css", "app.js", "demo.js", "favicon.svg", "theme.js", "saved-runs.json", "robots.txt"}))


def inspect(path, content):
    if path == GOOGLE_BUTTON:
        return [] if hashlib.sha256(content).hexdigest() == GOOGLE_BUTTON_SHA256 else ["unexpected Google sign-in artwork"]
    if path == FONT:
        return [] if hashlib.sha256(content).hexdigest() == FONT_SHA256 else ["unexpected font file"]
    if path == PREVIEW:
        return [] if hashlib.sha256(content).hexdigest() == PREVIEW_SHA256 else ["unexpected preview image"]
    if path == DEMO_GIF:
        return [] if hashlib.sha256(content).hexdigest() == DEMO_GIF_SHA256 else ["unexpected demo recording"]
    problems = []
    if not allowed(path):
        problems.append("not on publication allowlist")
    try:
        value = content.decode("utf-8")
    except UnicodeDecodeError:
        return problems + ["binary content is not allowed"]
    for label, pattern in PATTERNS.items():
        if re.search(pattern, value):
            problems.append(label)
    for match in re.finditer(r"(?m)^[ \t]*(?:export[ \t]+)?(?:GEMINI_API_KEY|OPENAI_API_KEY|GH_TOKEN|GITHUB_TOKEN|RELAY_TICKET_TOKEN|GOOGLE_CLIENT_SECRET|DATABASE_URL|POSTGRES_URL|RELAY_STRIPE_SANDBOX_KEY|RELAY_PILOT_STRIPE_KEY|RELAY_ZENDESK_TOKEN)[ \t]*=[ \t]*([^\r\n]*)$", value):
        candidate = match[1].strip().strip("\"'")
        if candidate not in {"", "your-key", "your-api-key"}:
            problems.append("nonempty credential assignment")
    return problems


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tracked", action="store_true", help="Audit index contents of all Git-tracked files")
    args = parser.parse_args()
    if args.tracked:
        names = subprocess.check_output(["git", "ls-files", "-z"], cwd=ROOT).decode().split("\0")
        files = [(name, subprocess.check_output(["git", "show", ":" + name], cwd=ROOT)) for name in names if name]
    else:
        files = [(str(p.relative_to(ROOT)), p.read_bytes()) for p in ROOT.rglob("*") if p.is_file() and allowed(str(p.relative_to(ROOT)))]
    failures = []
    for name, content in files:
        failures.extend((name, reason) for reason in inspect(name, content))
    if not files:
        failures.append(("publication", "no files found"))
    for name, reason in failures:
        print(f"BLOCKED {name}: {reason}")
    if not failures:
        print(f"Publication checks passed for {len(files)} files; no disallowed files or detected credentials.")
    return bool(failures)


if __name__ == "__main__":
    raise SystemExit(main())
