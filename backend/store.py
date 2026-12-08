"""小型 SQLite 存储；每次操作使用独立连接，避免跨线程共享连接。"""

import json
import sqlite3
import time
from contextlib import contextmanager
from .schemas import ModelConfig
from .settings import settings


@contextmanager
def db():
    """打开事务并自动提交/回滚；调用方必须使用参数化 SQL。"""
    connection = sqlite3.connect(settings.data / "manager.sqlite3", timeout=20)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def initialize():
    """幂等创建模型、会话、事件、请求和能力验证表。"""
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS models (id TEXT PRIMARY KEY, config TEXT NOT NULL, error TEXT);
        CREATE TABLE IF NOT EXISTS sessions (digest TEXT PRIMARY KEY, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, at REAL NOT NULL, elapsed REAL, ttft REAL, input_tokens INTEGER, output_tokens INTEGER, success INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS validations (name TEXT PRIMARY KEY, evidence TEXT NOT NULL, at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS generation_jobs (
            id TEXT PRIMARY KEY, params TEXT NOT NULL, status TEXT NOT NULL,
            created REAL NOT NULL, started REAL, finished REAL, gpu INTEGER, message TEXT
        );
        CREATE INDEX IF NOT EXISTS generation_jobs_queue ON generation_jobs(status, created);
        """)
        if not c.execute("SELECT 1 FROM metadata WHERE key='seeded'").fetchone():
            c.execute("INSERT OR IGNORE INTO models(id,config) VALUES(?,?)", ("qwen4", ModelConfig().model_dump_json()))
            c.execute("INSERT INTO metadata VALUES('seeded','1')")
        columns = {r[1] for r in c.execute("PRAGMA table_info(requests)")}
        for name in ("prefill_tps", "decode_tps", "cache_tokens", "processed_tokens"):
            if name not in columns:
                c.execute(f"ALTER TABLE requests ADD COLUMN {name} REAL")


def get_config() -> ModelConfig | None:
    """读取已登记配置；登记被删除时返回 None，不自动重新创建。"""
    with db() as c:
        row = c.execute("SELECT config FROM models WHERE id='qwen4'").fetchone()
    return ModelConfig.model_validate_json(row[0]) if row else None


def save_config(config: ModelConfig):
    """保存白名单配置；不接受任何密码或任意执行参数。"""
    with db() as c:
        c.execute("INSERT INTO models(id,config) VALUES('qwen4',?) ON CONFLICT(id) DO UPDATE SET config=excluded.config,error=NULL", (config.model_dump_json(),))


def event(kind: str, message: str):
    """记录有界事件；只保存最近 500 条。"""
    with db() as c:
        c.execute("INSERT INTO events(at,kind,message) VALUES(?,?,?)", (time.time(), kind, message[:2000]))
        c.execute("DELETE FROM events WHERE id NOT IN (SELECT id FROM events ORDER BY id DESC LIMIT 500)")


def validate_capability(name: str, evidence: dict):
    """保存实测证据；调用者应仅在真实验收后调用此函数。"""
    with db() as c:
        c.execute("INSERT OR REPLACE INTO validations VALUES(?,?,?)", (name, json.dumps(evidence, ensure_ascii=False), time.time()))


def validations():
    """返回能力证据，供界面区分实现与实测通过。"""
    with db() as c:
        return {r['name']: {"evidence": json.loads(r['evidence']), "at": r['at']} for r in c.execute("SELECT * FROM validations")}
