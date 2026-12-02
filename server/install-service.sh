#!/usr/bin/env bash
# Install the staged backend. Run this file with sudo on the server.
set -euo pipefail

cleanup_installer_unit() {
    if [[ ${SECRETARI_INSTALL_UNIT:-} =~ ^secretari-deploy-[0-9TZ]+\.service$ ]]; then
        rm -f -- "/run/systemd/system/${SECRETARI_INSTALL_UNIT}"
        systemctl daemon-reload
    fi
}
trap cleanup_installer_unit EXIT

if [[ ${EUID} -ne 0 ]]; then
    echo "Run this installer with sudo; it needs access to the service credentials and systemd." >&2
    exit 1
fi

if [[ ${1:-} == "--auto-detect-leither" ]]; then
    export SECRETARI_AUTO_DETECT_LEITHER=1
    shift
fi
if [[ $# -ne 0 ]]; then
    echo "Usage: sudo bash install-service.sh [--auto-detect-leither]" >&2
    exit 1
fi

backend_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
python="${backend_dir}/.venv/bin/python"
if [[ ! -x "$python" ]]; then
    echo "The staged backend Python environment is missing." >&2
    exit 1
fi

BACKEND_DIR="$backend_dir" "$python" - <<'PYTHON'
import ast
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from dotenv import dotenv_values

backend = Path(os.environ["BACKEND_DIR"]).resolve()
legacy = backend.parent
credentials = Path("/etc/secretari/server.env")
settings_file = legacy / ".env"
unit_file = Path("/etc/systemd/system/secretari.service")
if not settings_file.is_file():
    raise SystemExit("Missing the existing application settings file: " + str(settings_file))
values = dotenv_values(credentials) if credentials.is_file() else {}
legacy_values = dotenv_values(settings_file)
auto_detect = os.environ.get("SECRETARI_AUTO_DETECT_LEITHER") == "1"
api_key = (values.get("OPENAI_API_KEY") or legacy_values.get("OPENAI_API_KEY") or "").strip()
if not re.fullmatch(r"[A-Za-z0-9_-]{20,}", api_key):
    raise SystemExit("OPENAI_API_KEY is missing or malformed. No credentials have been printed.")
credentials.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
credentials.parent.chmod(0o700)

# Back up credentials and the old service privately before changing either.
stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
backup = Path("/etc/secretari/backups") / stamp
backup.mkdir(parents=True, mode=0o700)
backup.parent.chmod(0o700)
if credentials.is_file():
    shutil.copy2(credentials, backup / "server.env")
    (backup / "server.env").chmod(0o600)
shutil.copy2(settings_file, backup / "application.env")
(backup / "application.env").chmod(0o600)
if unit_file.is_file():
    shutil.copy2(unit_file, backup / "secretari.service")

signing_key = (values.get("JWT_SECRET_KEY") or "").strip()
if not signing_key:
    old_source = legacy / "fastapi_app.py"
    if old_source.is_file():
        for node in ast.parse(old_source.read_text()).body:
            if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == "SECRET_KEY" for target in node.targets):
                candidate = ast.literal_eval(node.value)
                if isinstance(candidate, str):
                    signing_key = candidate
                    break
    if not signing_key:
        signing_key = secrets.token_hex(32)
        print("Created a JWT signing key; clients will need to sign in again.")
    else:
        print("Preserved the existing JWT signing key; no credential values are displayed.")

# Normalize only the credentials we require, retaining other service settings.
existing = credentials.read_text() if credentials.is_file() else ""
lines = [line for line in existing.splitlines()
         if not re.match(r"^\s*(?:export\s+)?(?:OPENAI_API_KEY|JWT_SECRET_KEY)\s*=", line)]
if auto_detect:
    lines = [line for line in lines if not re.match(r"^\s*(?:export\s+)?LEITHER_PORT\s*=", line)]
lines.extend(["OPENAI_API_KEY=" + api_key, "JWT_SECRET_KEY=" + json.dumps(signing_key)])
if auto_detect or not values.get("LEITHER_PORT"):
    lines.append("LEITHER_PORT=auto")
if not values.get("OPENAI_KEY_LABEL"):
    lines.append("OPENAI_KEY_LABEL=secretari-production")
fd, temporary = tempfile.mkstemp(prefix=".server.env-", dir=credentials.parent)
try:
    os.fchmod(fd, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write("\n".join(lines).rstrip() + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, credentials)
finally:
    if Path(temporary).exists():
        Path(temporary).unlink()
credentials.chmod(0o600)

# Validate configuration without importing the app or making provider requests.
os.environ.update({name: value for name, value in dotenv_values(credentials).items() if value is not None})
os.environ["SETTINGS_FILE"] = str(settings_file)
os.environ["MODEL_CONFIG_FILE"] = str(settings_file)
os.environ["USAGE_DATABASE"] = "/var/lib/secretari/usage.sqlite3"
sys.path.insert(0, str(backend))
from runtime_config import Settings
settings = Settings.load()
print("Configuration ready; model=" + settings.model + "; key present=True")
print("Leither port mode=" + ("auto" if settings.leither_port is None else str(settings.leither_port)))

# The key has now been saved privately. Remove its legacy configuration entry
# while preserving ownership so the unprivileged backend can read live settings.
if "OPENAI_API_KEY" in legacy_values:
    status = settings_file.stat()
    content = "\n".join(line for line in settings_file.read_text().splitlines()
                        if not re.match(r"^\s*(?:export\s+)?OPENAI_API_KEY\s*=", line)) + "\n"
    descriptor, name = tempfile.mkstemp(prefix=".app-settings-", dir=legacy)
    try:
        os.fchown(descriptor, status.st_uid, status.st_gid)
        os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "w") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, settings_file)
    finally:
        if Path(name).exists():
            Path(name).unlink()
    print("Moved the OpenAI credential out of the live application settings file.")

unit = (backend / "secretari.service").read_text()
unit = unit.replace("/home/pi/secretari/server", str(backend))
unit = unit.replace("/home/pi/secretari/.env", str(settings_file))
unit_file.write_text(unit)
unit_file.chmod(0o644)
print("Installed service unit; private rollback files are in " + str(backup))
PYTHON

systemctl daemon-reload
systemctl reset-failed secretari.service
systemctl enable secretari.service
systemctl restart secretari.service

echo "Service restart requested. Inspect it with: systemctl status secretari.service"
echo "Model edits in ${backend_dir%/server}/.env are polled every five seconds."
