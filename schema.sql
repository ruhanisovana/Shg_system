
PRAGMA foreign_keys = ON;

-- ==========================================
-- GROUPS
-- ==========================================

CREATE TABLE IF NOT EXISTS groups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_name TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- ==========================================
-- COLLECTORS
-- ==========================================

CREATE TABLE IF NOT EXISTS collectors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    pin_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,

    FOREIGN KEY (group_id)
        REFERENCES groups(id),

    UNIQUE (group_id, id)
);

-- ==========================================
-- MEMBERS
-- ==========================================

CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    phone_number TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,

    FOREIGN KEY (group_id)
        REFERENCES groups(id),

    UNIQUE (group_id, id)
);

-- ==========================================
-- PAYMENTS
-- ==========================================

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    group_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    collector_id INTEGER NOT NULL,
    amount_paise INTEGER NOT NULL,
    category TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    note TEXT,

    FOREIGN KEY (group_id)
        REFERENCES groups(id),

    FOREIGN KEY (group_id, member_id)
        REFERENCES members(group_id, id),

    FOREIGN KEY (group_id, collector_id)
        REFERENCES collectors(group_id, id),

    CHECK (amount_paise > 0),

    CHECK (category IN (
        'savings',
        'loan_principal',
        'interest',
        'other'
    ))
);

-- ==========================================
-- INDEXES
-- ==========================================

CREATE INDEX IF NOT EXISTS idx_members_group
ON members(group_id);

CREATE INDEX IF NOT EXISTS idx_payments_group_date
ON payments(group_id, recorded_at);

CREATE INDEX IF NOT EXISTS idx_payments_member
ON payments(group_id, member_id);

CREATE INDEX IF NOT EXISTS idx_collectors_group
ON collectors(group_id);
