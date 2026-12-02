"""A local request ledger. Never stores API keys, JWTs, passwords, or prompt content."""

import ipaddress
import sqlite3
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def connection_metadata(connection, store_client_ip=False):
    peer = connection.client.host if connection.client else ""
    try:
        trusted = ipaddress.ip_address(peer).is_loopback
    except ValueError:
        trusted = False
    headers = connection.headers
    country = None
    ip = peer
    if trusted:
        forwarded = headers.get("cf-connecting-ip", "")
        try:
            ip = str(ipaddress.ip_address(forwarded))
        except ValueError:
            ip = peer
        candidate = headers.get("cf-ipcountry", "").upper()
        if len(candidate) == 2 and candidate.isalpha() and candidate not in {"XX", "T1"}:
            country = candidate
    agent = headers.get("user-agent", "").lower()
    platform = "android" if "android" in agent or "okhttp" in agent else "ios" if any(x in agent for x in ["iphone", "ipad", "cfnetwork", "darwin"]) else "unknown"
    return {"country": country, "client_ip": ip if store_client_ip else None, "platform": platform}


class UsageStore:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.connection = sqlite3.connect(path, timeout=10)
        path.chmod(0o600)
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript("""
            CREATE TABLE IF NOT EXISTS requests (
                request_id TEXT PRIMARY KEY, started_at TEXT NOT NULL,
                finished_at TEXT, user_id TEXT, username TEXT, country TEXT,
                client_ip TEXT, platform TEXT, provider TEXT, model TEXT,
                key_label TEXT, prompt_type TEXT, input_characters INTEGER,
                status TEXT NOT NULL, error_type TEXT, duration_ms INTEGER,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                provider_cost_usd REAL NOT NULL DEFAULT 0,
                billed_cost_usd REAL NOT NULL DEFAULT 0,
                cost_incomplete INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS completions (
                request_id TEXT NOT NULL, chunk_index INTEGER NOT NULL,
                provider_response_id TEXT, input_tokens INTEGER NOT NULL,
                output_tokens INTEGER NOT NULL, provider_cost_usd REAL,
                billed_cost_usd REAL,
                PRIMARY KEY (request_id, chunk_index)
            );
            CREATE INDEX IF NOT EXISTS request_time ON requests(started_at);
            CREATE INDEX IF NOT EXISTS request_user ON requests(user_id);
        """)
        # A process restart can leave requests open; retain them as interrupted.
        self.connection.execute("UPDATE requests SET status='interrupted', finished_at=? WHERE status='started'", (utc_now(),))
        self.connection.commit()

    def start(self, user, metadata, payload, model, key_label):
        request_id = str(uuid.uuid4())
        self.connection.execute(
            "INSERT INTO requests (request_id, started_at, user_id, username, country, client_ip, platform, provider, model, key_label, prompt_type, input_characters, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'started')",
            (request_id, utc_now(), user.id, user.username, metadata["country"], metadata["client_ip"], metadata["platform"], payload.parameters.llm, model, key_label, payload.input.prompt_type, len(payload.input.rawtext)),
        )
        self.connection.commit()
        return request_id

    def completion(self, request_id, chunk_index, response_id, input_tokens, output_tokens, cost, billed_cost):
        with self.connection:
            self.connection.execute(
                "INSERT INTO completions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (request_id, chunk_index, response_id, input_tokens, output_tokens, cost, billed_cost),
            )
            self.connection.execute(
                "UPDATE requests SET input_tokens=input_tokens+?, output_tokens=output_tokens+?, provider_cost_usd=provider_cost_usd+COALESCE(?,0), billed_cost_usd=billed_cost_usd+COALESCE(?,0), cost_incomplete=MAX(cost_incomplete, ?) WHERE request_id=?",
                (input_tokens, output_tokens, cost, billed_cost, int(cost is None or billed_cost is None), request_id),
            )

    def finish(self, request_id, status, duration_ms, error_type=None):
        with self.connection:
            self.connection.execute(
                "UPDATE requests SET status=?, finished_at=?, duration_ms=?, error_type=? WHERE request_id=?",
                (status, utc_now(), duration_ms, error_type, request_id),
            )

    def close(self):
        self.connection.close()

    def prune(self):
        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(days=90)).isoformat()
        ip_cutoff = (now - timedelta(days=7)).isoformat()
        with self.connection:
            self.connection.execute("DELETE FROM completions WHERE request_id IN (SELECT request_id FROM requests WHERE started_at < ?)", (cutoff,))
            self.connection.execute("DELETE FROM requests WHERE started_at < ?", (cutoff,))
            self.connection.execute("UPDATE requests SET client_ip=NULL WHERE started_at < ?", (ip_cutoff,))


def summarize(path, since=None):
    """Open an existing ledger read-only; usable without application credentials."""
    path = Path(path).expanduser().resolve()
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        rows = [dict(row) for row in connection.execute(
            "SELECT request_id, started_at, finished_at, user_id, username, country, platform, provider, model, key_label, status, input_tokens, output_tokens, provider_cost_usd, billed_cost_usd, cost_incomplete FROM requests WHERE (? IS NULL OR started_at >= ?) ORDER BY started_at",
            (since, since),
        )]
        users = {}
        for row in rows:
            key = row["user_id"] or row["username"] or "unknown"
            user = users.setdefault(key, {"user_id": key, "username": row["username"], "requests": 0, "tokens": 0, "provider_cost_usd": 0, "billed_cost_usd": 0, "last_seen": row["started_at"]})
            user["requests"] += 1
            user["tokens"] += row["input_tokens"] + row["output_tokens"]
            user["provider_cost_usd"] += row["provider_cost_usd"]
            user["billed_cost_usd"] += row["billed_cost_usd"]
            user["last_seen"] = row["started_at"]
        return {"source": str(path), "since": since, "requests": len(rows), "users": sorted(users.values(), key=lambda row: row["provider_cost_usd"], reverse=True), "countries": dict(Counter(row["country"] or "unknown" for row in rows)), "platforms": dict(Counter(row["platform"] for row in rows)), "statuses": dict(Counter(row["status"] for row in rows)), "requests_with_incomplete_cost": sum(row["cost_incomplete"] for row in rows), "provider_cost_usd": sum(row["provider_cost_usd"] for row in rows), "billed_cost_usd": sum(row["billed_cost_usd"] for row in rows)}
    finally:
        connection.close()
