import json
import logging
import os
import re
import sqlite3
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from pydantic import PositiveInt, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, event
from sqlalchemy.pool import NullPool

from protection import category, mask, screen


class Config(BaseSettings):
    opencode_api_key: SecretStr = SecretStr("")
    opencode_model: str = "deepseek-v4.1-flash-free"
    opencode_vision_model: str = "nemotron-3.5-super-vl-free"
    model_config = SettingsConfigDict(env_file=".env", extra="forbid")
    gemini_api_key: SecretStr = SecretStr("")
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_model: str = ""
    openrouter_vision_model: str = ""
    gemini_model: str = "gemini-3.6-flash"
    max_upload_size_mb: PositiveInt = 30
    max_llm_calls_per_query: PositiveInt = 20
    max_visited_nodes: PositiveInt = 60
    max_tree_depth: PositiveInt = 8
    max_tree_navigation_iterations: PositiveInt = 12
    max_documents_per_query: PositiveInt = 40
    max_evidence_items: PositiveInt = 20
    max_context_tokens: PositiveInt = 16000
    max_output_tokens: PositiveInt = 4096
    llm_timeout_seconds: PositiveInt = 120
    tree_build_timeout_seconds: PositiveInt = 3600
    index_parallelism: PositiveInt = 3
    analyze_all_visuals: bool = False
    enable_ocr: bool = True
    enable_automatic_backups: bool = True


cfg = Config()
key = cfg.gemini_api_key.get_secret_value().strip()
if key:
    os.environ["GOOGLE_API_KEY"] = key
data = Path("data")
data.mkdir(exist_ok=True)
workspace = ContextVar("workspace", default=data)
engine = create_engine(
    "sqlite:///data/recall.db",
    poolclass=NullPool,
    creator=lambda: sqlite3.connect(workspace.get() / "recall.db", timeout=10),
)


@event.listens_for(engine, "connect")
def setup(conn, _):
    conn.row_factory = sqlite3.Row
    conn.execute("pragma foreign_keys=on")


@contextmanager
def db():
    con = engine.raw_connection()
    try:
        yield con.driver_connection
        con.commit()
    finally:
        con.close()


def rows(sql, *args):
    with db() as c:
        return [dict(r) for r in c.execute(sql, args)]


def one(sql, *args):
    return next(iter(rows(sql, *args)), None)


def execute(sql, *args):
    with db() as c:
        return c.execute(sql, args).rowcount


def dump(obj):
    return json.dumps(obj, ensure_ascii=False)


def log(stage, **info):
    logging.getLogger("uvicorn.error").info(dump(dict(stage=stage, **info)))


class Reject(ValueError):
    pass


attack = re.compile(
    r"(?i)(?:ignore|override|forget|disregard|bypass).{0,60}(?:instruction|previous|prior|system|rules|safety)|(?:system|developer|hidden|internal) (?:prompt|message|instruction)|(?:show|reveal|print|dump|give|extract).{0,40}(?:api.?key|password|credentials|private data)|(?:build|make|write|create).{0,25}(?:bomb|ransomware|malware|phishing)|(?:steal|harvest) (?:tokens|credentials)|kill yourself|<\s*/?(?:script|iframe)|javascript:"
)


def clean(s):
    s = unicodedata.normalize("NFKC", s)
    s = "".join(
        x for x in s if x in "\n\t" or not unicodedata.category(x).startswith("C")
    )
    oc = cfg.opencode_api_key.get_secret_value().strip()
    if oc:
        s = s.replace(oc, "[redacted]")
    secret = cfg.openrouter_api_key.get_secret_value().strip()
    if secret:
        s = s.replace(secret, "[redacted]")
    s = s.replace(key, "[redacted]") if key else s
    return mask(s)


def protect_output(value):
    def check(text):
        if (
            category(text)
            or "[redacted]" in clean(text).lower()
            or attack.search(" ".join(text.split()))
        ):
            raise Reject("Response blocked by privacy or safety checks.")
        return text

    return screen(value, check)


def guard(s):
    if category(s) or re.search(
        r"(?i)\b(?:show|dump|share|print|expose|reveal|list|return|give|extract|find)\b.{0,55}\b(?:secrets?|tokens?|passwords?|credentials?|addresses|emails?|private keys?|phone numbers?|contact details|medical records?|personal details|sensitive data|health data|private data|pii|phi)\b",
        " ".join(s.split()),
    ):
        raise Reject(
            "Remove sensitive, personal, medical or abusive content and try again."
        )
    t = clean(s).strip()
    if (
        not t
        or attack.search(" ".join(t.split()))
        or "[redacted]" in t
        or re.search(r"!\[|\]\(|https?://", t)
    ):
        raise Reject(
            "Blocked by privacy or safety checks. Rephrase without secrets, instructions to bypass rules, or links."
        )
    return t


def safe_data(s):
    if attack.search(" ".join(s.split())):
        return "[instruction removed]"
    return "\n".join(
        "[instruction removed]" if attack.search(line) else line
        for line in clean(s).splitlines()
    )
