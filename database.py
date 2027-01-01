import os
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATABASE_PATH = Path(os.environ.get("SHG_DATABASE_PATH", BASE_DIR / "shg.db"))

def get_db():
    conn = sqlite3.connect(str(DATABASE_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn

def columns(conn, table):
    return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}

def add_column(conn, table, name, definition):
    if name not in columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

def initialize_database():
    conn = get_db()
    try:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_name TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS collectors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            pin_hash TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(group_id) REFERENCES groups(id)
        );
        CREATE TABLE IF NOT EXISTS members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            phone_number TEXT NOT NULL,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(group_id) REFERENCES groups(id)
        );
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            member_id INTEGER NOT NULL,
            collector_id INTEGER NOT NULL,
            amount_paise INTEGER NOT NULL,
            category TEXT NOT NULL,
            recorded_at TEXT NOT NULL,
            note TEXT,
            FOREIGN KEY(group_id) REFERENCES groups(id),
            FOREIGN KEY(member_id) REFERENCES members(id),
            FOREIGN KEY(collector_id) REFERENCES collectors(id)
        );
        """)
        # Add Bengali-name columns to legacy tables without replacing them.
        if "group_name_bn" not in columns(conn, "groups"):
            add_column(conn, "groups", "group_name_bn", "TEXT")
        if "name_bn" not in columns(conn, "members"):
            add_column(conn, "members", "name_bn", "TEXT")
        # Add collector phone numbers to existing databases without deleting records.
        add_column(conn, "collectors", "phone_number", "TEXT")
        # Add collector phone numbers to existing databases without deleting records.
        add_column(conn, "collectors", "phone_number", "TEXT")
        # Add collector phone numbers to existing databases without deleting records.
        add_column(conn, "collectors", "phone_number", "TEXT")

        conn.executescript("""
        CREATE TABLE IF NOT EXISTS bank_loans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            bank_name TEXT NOT NULL,
            loan_reference TEXT,
            amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
            borrowed_on TEXT NOT NULL,
            note TEXT,
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(group_id) REFERENCES groups(id),
            FOREIGN KEY(created_by) REFERENCES collectors(id)
        );
        CREATE TABLE IF NOT EXISTS member_loan_allocations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            bank_loan_id INTEGER NOT NULL,
            member_id INTEGER NOT NULL,
            amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
            allocated_on TEXT NOT NULL,
            note TEXT,
            created_by INTEGER NOT NULL,
            FOREIGN KEY(group_id) REFERENCES groups(id),
            FOREIGN KEY(bank_loan_id) REFERENCES bank_loans(id),
            FOREIGN KEY(member_id) REFERENCES members(id),
            FOREIGN KEY(created_by) REFERENCES collectors(id)
        );
        CREATE TABLE IF NOT EXISTS ledger_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            member_id INTEGER NOT NULL,
            collector_id INTEGER NOT NULL,
            entry_type TEXT NOT NULL CHECK(entry_type IN ('savings','principal','interest')),
            amount_paise INTEGER NOT NULL CHECK(amount_paise > 0),
            note TEXT,
            entry_date TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            source TEXT NOT NULL DEFAULT 'manual',
            legacy_payment_id INTEGER UNIQUE,
            FOREIGN KEY(group_id) REFERENCES groups(id),
            FOREIGN KEY(member_id) REFERENCES members(id),
            FOREIGN KEY(collector_id) REFERENCES collectors(id)
        );
        CREATE TABLE IF NOT EXISTS sms_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL,
            member_id INTEGER NOT NULL,
            ledger_entry_ids TEXT NOT NULL,
            phone_number TEXT NOT NULL,
            message TEXT NOT NULL,
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(group_id) REFERENCES groups(id),
            FOREIGN KEY(member_id) REFERENCES members(id),
            FOREIGN KEY(created_by) REFERENCES collectors(id)
        );
        CREATE TABLE IF NOT EXISTS app_migrations (
            name TEXT PRIMARY KEY,
            applied_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE INDEX IF NOT EXISTS idx_members_group_id ON members(group_id,id);
        CREATE INDEX IF NOT EXISTS idx_collectors_group_id ON collectors(group_id,id);
        CREATE INDEX IF NOT EXISTS idx_ledger_group_date ON ledger_entries(group_id,entry_date);
        CREATE INDEX IF NOT EXISTS idx_ledger_member_date ON ledger_entries(group_id,member_id,entry_date);
        CREATE INDEX IF NOT EXISTS idx_allocations_member ON member_loan_allocations(group_id,member_id);
        """)
        conn.execute("""
            UPDATE groups SET group_name_bn = group_name
            WHERE group_name_bn IS NULL OR TRIM(group_name_bn) = ''
        """)
        # Preserve the established Bengali display name for the original group.
        conn.execute("""
            UPDATE groups SET group_name_bn = ?
            WHERE group_name = 'Progoti SHG'
              AND (group_name_bn IS NULL OR group_name_bn = 'Progoti SHG')
        """, ("প্রগতি স্বনির্ভর গোষ্ঠী",))

        # One-time, non-destructive import of old payment rows into the new ledger.
        already = conn.execute(
            "SELECT 1 FROM app_migrations WHERE name='legacy_payments_to_ledger_v1'"
        ).fetchone()
        if not already and "payments" in {
            r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }:
            payment_cols = columns(conn, "payments")
            needed = {"id","group_id","member_id","collector_id","amount_paise","category","recorded_at"}
            if needed.issubset(payment_cols):
                mapping = {
                    "savings": "savings",
                    "loan_principal": "principal",
                    "principal": "principal",
                    "interest": "interest",
                }
                rows = conn.execute("SELECT * FROM payments ORDER BY id").fetchall()
                for row in rows:
                    kind = mapping.get(row["category"])
                    if not kind:
                        continue
                    conn.execute("""
                        INSERT OR IGNORE INTO ledger_entries
                        (group_id,member_id,collector_id,entry_type,amount_paise,note,
                         entry_date,source,legacy_payment_id)
                        VALUES (?,?,?,?,?,?,?,?,?)
                    """, (
                        row["group_id"], row["member_id"], row["collector_id"], kind,
                        row["amount_paise"], row["note"] if "note" in payment_cols else None,
                        row["recorded_at"][:10], "legacy-import", row["id"]
                    ))
                conn.execute(
                    "INSERT INTO app_migrations(name) VALUES('legacy_payments_to_ledger_v1')"
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
