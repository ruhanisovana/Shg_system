import os
import secrets
import sqlite3
import urllib.parse

from datetime import date, datetime, timedelta, timezone
from functools import wraps
from pathlib import Path

from flask import (
    Flask, render_template, render_template_string,
    request, redirect, url_for, session, flash, abort
)

from werkzeug.security import (
    generate_password_hash, check_password_hash
)

from itsdangerous import URLSafeTimedSerializer, BadSignature

from database import get_db, initialize_database

from name_utils import (
    transliterate_name, money_to_paise, digits_to_ascii, display_name, display_group
)


app = Flask(__name__)

@app.template_filter("bn_name")
def bn_name(value, saved=None):
    from name_utils import display_name
    return display_name(value, saved)

@app.template_filter("bn_group")
def bn_group(value, saved=None):
    from name_utils import display_group
    return display_group(value, saved)


# ---------------------------------
# SECRET KEY AND CONFIGURATION
# ---------------------------------

secret_file = Path(__file__).resolve().parent / "shg_secret_key.txt"

app.secret_key = os.environ.get("SHG_SECRET_KEY") or (
    secret_file.read_text().strip()
    if secret_file.exists()
    else secrets.token_hex(32)
)

if not secret_file.exists() and not os.environ.get("SHG_SECRET_KEY"):
    secret_file.write_text(app.secret_key, encoding="utf-8")

app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("SHG_HTTPS") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30)
)

initialize_database()

# ---------------------------------
# PUBLIC WEBSITE ADDRESS
# ---------------------------------

# Set SHG_PUBLIC_BASE_URL to your actual public HTTPS address.
# Example format: https://your-shg-app.onrender.com
# Do not use localhost or 127.0.0.1 for member SMS links.

PUBLIC_BASE_URL = os.environ.get(
    "SHG_PUBLIC_BASE_URL", ""
).strip().rstrip("/")

history_signer = URLSafeTimedSerializer(
    app.secret_key,
    salt="personal-member-history-v1"
)

# ---------------------------------
# BENGALI DATE AND MONEY
# ---------------------------------

MONTHS = [
    "জানুয়ারি", "ফেব্রুয়ারি", "মার্চ",
    "এপ্রিল", "মে", "জুন", "জুলাই",
    "আগস্ট", "সেপ্টেম্বর", "অক্টোবর",
    "নভেম্বর", "ডিসেম্বর"
]

WEEKDAYS = [
    "সোমবার", "মঙ্গলবার", "বুধবার",
    "বৃহস্পতিবার", "শুক্রবার",
    "শনিবার", "রবিবার"
]

IST = timezone(timedelta(hours=5, minutes=30))

CATEGORIES = {
    "savings": "সঞ্চয়",
    "principal": "আসল",
    "interest": "সুদ"
}


def today_local():
    return datetime.now(IST).date()


def normalize_phone(value):
    digits = digits_to_ascii(str(value or "").strip())
    digits = "".join(ch for ch in digits if ch.isdigit())
    if digits.startswith("91") and len(digits) == 12: digits = digits[2:]
    if digits.startswith("0") and len(digits) == 11: digits = digits[1:]
    return digits if len(digits) == 10 and digits[0] in "6789" else ""


def bn_digits(value):
    return str(value).translate(
        str.maketrans("0123456789", "০১২৩৪৫৬৭৮৯")
    )


@app.template_filter("bn_date")
def bn_date(value):
    try:
        d = date.fromisoformat(str(value)[:10])
        return (
            f"{bn_digits(d.day)} {MONTHS[d.month-1]} "
            f"{bn_digits(d.year)}, {WEEKDAYS[d.weekday()]}"
        )
    except (ValueError, TypeError):
        return str(value or "—")


@app.template_filter("bn_month")
def bn_month(value):
    try:
        d = date.fromisoformat(str(value)[:7] + "-01")
        return f"{MONTHS[d.month-1]} {bn_digits(d.year)}"
    except (ValueError, TypeError):
        return str(value or "—")


def bn_money(paise):
    amount = int(paise or 0)
    whole, fraction = divmod(amount, 100)
    return "₹" + bn_digits(f"{whole:,}.{fraction:02d}")


@app.template_filter("rupees")
def rupees(paise):
    return f"{int(paise or 0) / 100:,.2f}"


@app.context_processor
def common_dates():
    d = today_local()
    return dict(
        today=d.isoformat(),
        current_month=d.strftime("%Y-%m")
    )


# ---------------------------------
# COLLECTOR LOGIN
# ---------------------------------

def login_required(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        if not session.get("collector_id") or not session.get("group_id"):
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapped


def current_group():
    conn = get_db()
    try:
        return conn.execute(
            "SELECT * FROM groups WHERE id=?",
            (session["group_id"],)
        ).fetchone()
    finally:
        conn.close()


# ---------------------------------
# MEMBER BALANCES
# ---------------------------------

def get_member_balances(conn, group_id):
    return conn.execute("""
        SELECT m.*,

        COALESCE((
            SELECT SUM(a.amount_paise)
            FROM member_loan_allocations a
            WHERE a.group_id=m.group_id
            AND a.member_id=m.id
        ),0) AS loan_received,

        COALESCE((
            SELECT SUM(e.amount_paise)
            FROM ledger_entries e
            WHERE e.group_id=m.group_id
            AND e.member_id=m.id
            AND e.entry_type='principal'
        ),0) AS principal_paid,

        COALESCE((
            SELECT SUM(e.amount_paise)
            FROM ledger_entries e
            WHERE e.group_id=m.group_id
            AND e.member_id=m.id
            AND e.entry_type='interest'
        ),0) AS interest_paid,

        COALESCE((
            SELECT SUM(e.amount_paise)
            FROM ledger_entries e
            WHERE e.group_id=m.group_id
            AND e.member_id=m.id
            AND e.entry_type='savings'
        ),0) AS savings_total

        FROM members m
        WHERE m.group_id=? AND m.active=1
        ORDER BY m.name
    """, (group_id,)).fetchall()


# ---------------------------------
# PERSONAL MEMBER HISTORY LINK
# ---------------------------------

def personal_history_url(group_id, member_id):
    if not PUBLIC_BASE_URL.startswith("https://"):
        return ""

    token = history_signer.dumps({
        "group_id": int(group_id),
        "member_id": int(member_id)
    })

    return (
        PUBLIC_BASE_URL
        + url_for("personal_history", token=token)
    )


# ---------------------------------
# BENGALI SMS RECEIPT
# ---------------------------------

def make_receipt_message(group, member, rows):
    group_name = display_group(group["group_name"], group["group_name_bn"])

    member_name = display_name(member["name"], member["name_bn"])
    entry_date = bn_date(member["entry_date"])
    collector_name = display_name(member["collector_name"])

    amounts = {
        "savings": 0,
        "principal": 0,
        "interest": 0
    }

    for row in rows:
        kind = row["entry_type"]
        if kind in amounts:
            amounts[kind] += row["amount_paise"]

    labels = [
        ("savings", "সঞ্চয় জমা"),
        ("principal", "ঋণের আসল পরিশোধ"),
        ("interest", "ঋণের সুদ পরিশোধ")
    ]

    lines = [
        group_name,
        f"সদস্য: {member_name}",
        "",
        (
            f"{entry_date} তারিখে আপনি আমাদের "
            f"{group_name}-এ যে টাকা জমা দিয়েছেন, "
            "তার বিবরণ নিচে দেওয়া হলো।"
        ),
        ""
    ]

    for kind, label in labels:
        if amounts[kind] > 0:
            lines.append(
                f"{label}: {bn_money(amounts[kind])}"
            )

    lines.extend([
        "",
        f"মোট জমা: {bn_money(sum(amounts.values()))}",
        "",
        f"টাকা গ্রহণ করেছেন: {collector_name}",
        "",
        "এই বার্তাটি আপনার গোষ্ঠীতে জমা দেওয়া টাকার রসিদ।"
    ])

    # Each member receives their own personal history link.

    link = personal_history_url(
        member["group_id"],
        member["member_id"]
    )

    if link:
        lines.extend([
            "",
            (
                "আপনার সমস্ত মাসের সঞ্চয়, ঋণ, আসল ও সুদের "
                "সম্পূর্ণ ব্যক্তিগত হিসাব দেখতে নিচের লিংকে চাপ দিন।"
            ),
            link,
            "",
            "এই ব্যক্তিগত লিংক অন্য কাউকে দেবেন না।"
        ])

    return "\n".join(lines)


# ---------------------------------
# HOME
# ---------------------------------

@app.route("/")
def index():
    return redirect(
        url_for("dashboard")
        if session.get("collector_id")
        else url_for("login")
    )


# ---------------------------------
# GROUP SETUP
# ---------------------------------

@app.route("/setup", methods=["GET", "POST"])
def setup():
    if request.method == "POST":
        group_name = request.form.get("group_name", "").strip()
        collector_name = request.form.get("collector_name", "").strip()
        collector_phone = normalize_phone(request.form.get("collector_phone"))

        if not group_name or not collector_name or not collector_phone:
            flash("দলের নাম, সংগ্রাহকের নাম এবং সঠিক ১০ সংখ্যার মোবাইল নম্বর দিন।")
            return render_template("setup.html")

        conn = get_db()
        try:
            if conn.execute(
                "SELECT 1 FROM groups WHERE lower(group_name)=lower(?)",
                (group_name,)
            ).fetchone():
                flash("এই দলের নাম আগে থেকেই আছে। লগইন করুন।")
                return render_template("setup.html")

            cur = conn.execute(
                "INSERT INTO groups(group_name,group_name_bn) VALUES(?,?)",
                (group_name, display_group(group_name))
            )
            gid = cur.lastrowid
            cur = conn.execute("""
                INSERT INTO collectors(group_id,name,phone_number,pin_hash)
                VALUES(?,?,?,?)
            """, (gid, collector_name, collector_phone, ""))

            conn.commit()
            session.clear()
            session.update(
                collector_id=cur.lastrowid,
                group_id=gid,
                collector_name=collector_name
            )
            session.permanent = True
            return redirect(url_for("dashboard"))
        except sqlite3.Error:
            conn.rollback()
            flash("দল তৈরি করা যায়নি। আবার চেষ্টা করুন।")
        finally:
            conn.close()

    return render_template("setup.html")


# ---------------------------------
# LOGIN
# ---------------------------------

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        group_name=request.form.get("group_name","").strip()
        collector_name=request.form.get("collector_name","").strip()
        phone=normalize_phone(request.form.get("phone_number"))
        if not phone:
            flash("সঠিক ১০ সংখ্যার মোবাইল নম্বর দিন।"); return render_template("login.html")
        conn=get_db()
        try:
            row=conn.execute("""SELECT c.*,g.group_name FROM collectors c JOIN groups g ON g.id=c.group_id
                WHERE lower(g.group_name)=lower(?) AND lower(c.name)=lower(?) AND c.phone_number=? AND c.active=1""",(group_name,collector_name,phone)).fetchone()
            if row:
                session.clear(); session.update(collector_id=row["id"],group_id=row["group_id"],collector_name=row["name"])
                session.permanent=True; return redirect(url_for("dashboard"))
            flash("দলের নাম, সংগ্রাহকের নাম অথবা নিবন্ধিত মোবাইল নম্বর মেলেনি।")
        finally: conn.close()
    return render_template("login.html")


# ---------------------------------
# ADD COLLECTOR
# ---------------------------------

@app.route("/collectors/add", methods=["POST"])
@login_required
def add_collector():
    name=request.form.get("name","").strip(); phone=normalize_phone(request.form.get("phone_number"))
    if not name or not phone:
        flash("সংগ্রাহকের নাম এবং সঠিক ১০ সংখ্যার মোবাইল নম্বর দিন।"); return redirect(url_for("collectors_page"))
    conn=get_db()
    try:
        if conn.execute("SELECT 1 FROM collectors WHERE group_id=? AND lower(name)=lower(?) AND active=1",(session["group_id"],name)).fetchone():
            flash("এই নামে সংগ্রাহক আগে থেকেই আছেন।")
        elif conn.execute("SELECT 1 FROM collectors WHERE group_id=? AND phone_number=? AND active=1",(session["group_id"],phone)).fetchone():
            flash("এই মোবাইল নম্বরটি অন্য সংগ্রাহকের নামে নিবন্ধিত।")
        else:
            conn.execute("INSERT INTO collectors(group_id,name,phone_number,pin_hash) VALUES(?,?,?,?)",(session["group_id"],name,phone,""))
            conn.commit(); flash("নতুন সংগ্রাহক যোগ হয়েছে।")
    except sqlite3.Error:
        conn.rollback(); flash("সংগ্রাহক যোগ করা যায়নি।")
    finally: conn.close()
    return redirect(url_for("collectors_page"))

@app.route("/collectors/<int:collector_id>/phone", methods=["POST"])
@login_required
def update_collector_phone(collector_id):
    phone = normalize_phone(request.form.get("phone_number"))
    if not phone:
        flash("সঠিক ১০ সংখ্যার মোবাইল নম্বর দিন।")
        return redirect(url_for("collectors_page"))

    conn = get_db()
    try:
        collector = conn.execute("""
            SELECT id FROM collectors
            WHERE id=? AND group_id=? AND active=1
        """, (collector_id, session["group_id"])).fetchone()

        if not collector:
            abort(404)

        duplicate = conn.execute("""
            SELECT 1 FROM collectors
            WHERE group_id=? AND phone_number=? AND active=1 AND id<>?
        """, (session["group_id"], phone, collector_id)).fetchone()

        if duplicate:
            flash("এই নম্বরটি অন্য সংগ্রাহকের নামে নিবন্ধিত।")
        else:
            conn.execute("""
                UPDATE collectors SET phone_number=?
                WHERE id=? AND group_id=?
            """, (phone, collector_id, session["group_id"]))
            conn.commit()
            flash("সংগ্রাহকের মোবাইল নম্বর সংরক্ষণ হয়েছে।")
    except sqlite3.Error:
        conn.rollback()
        flash("নম্বর সংরক্ষণ করা যায়নি। আবার চেষ্টা করুন।")
    finally:
        conn.close()

    return redirect(url_for("collectors_page"))


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------
# DASHBOARD
# ---------------------------------

@app.route("/dashboard")
@login_required
def dashboard():
    conn = get_db()

    try:
        group = conn.execute("""
            SELECT * FROM groups WHERE id=?
        """, (session["group_id"],)).fetchone()

        members = get_member_balances(
            conn, session["group_id"]
        )

        bank_total = conn.execute("""
            SELECT COALESCE(SUM(amount_paise),0)
            FROM bank_loans WHERE group_id=?
        """, (session["group_id"],)).fetchone()[0]

        allocated = conn.execute("""
            SELECT COALESCE(SUM(amount_paise),0)
            FROM member_loan_allocations
            WHERE group_id=?
        """, (session["group_id"],)).fetchone()[0]

        outstanding = conn.execute("""
            SELECT COALESCE(SUM(a.amount_paise),0) -
            COALESCE((
                SELECT SUM(e.amount_paise)
                FROM ledger_entries e
                WHERE e.group_id=? AND e.entry_type='principal'
            ),0)
            FROM member_loan_allocations a
            WHERE a.group_id=?
        """, (
            session["group_id"],
            session["group_id"]
        )).fetchone()[0]

        month = today_local().strftime("%Y-%m")

        paid_ids = {
            r[0] for r in conn.execute("""
                SELECT DISTINCT member_id
                FROM ledger_entries
                WHERE group_id=? AND substr(entry_date,1,7)=?
            """, (session["group_id"], month))
        }

        return render_template(
            "dashboard.html",
            paid_ids=paid_ids,
            group=group,
            members=members,
            bank_total=bank_total,
            allocated=allocated,
            outstanding=outstanding,
            collector_name=session.get("collector_name")
        )

    finally:
        conn.close()


# ---------------------------------
# MEMBERS AND COLLECTORS
# ---------------------------------

@app.route("/members")
@login_required
def members_page():
    conn = get_db()

    try:
        members = get_member_balances(
            conn, session["group_id"]
        )
        return render_template("members.html", members=members)

    finally:
        conn.close()


@app.route("/collectors")
@login_required
def collectors_page():
    conn=get_db()
    try:
        collectors = conn.execute("""
            SELECT id,name,phone_number FROM collectors
            WHERE group_id=? AND active=1 ORDER BY name
        """, (session["group_id"],)).fetchall()
        return render_template("collectors.html", collectors=collectors)
    finally: conn.close()

@app.route("/collect/<int:member_id>")
@login_required
def collect(member_id):
    conn = get_db()

    try:
        members = get_member_balances(
            conn, session["group_id"]
        )

        member = next(
            (m for m in members if m["id"] == member_id),
            None
        )

        if not member:
            abort(404)

        return render_template("collect.html", member=member)

    finally:
        conn.close()


@app.route("/members/add", methods=["POST"])
@login_required
def add_member():
    name = request.form.get("name", "").strip()

    phone = "".join(
        ch for ch in digits_to_ascii(
            request.form.get("phone_number", "")
        ) if ch.isdigit()
    )

    if not name or len(phone) < 10 or len(phone) > 15:
        flash("সদস্যের নাম এবং সঠিক ফোন নম্বর দিন।")
        return redirect(url_for("members_page"))

    try:
        name_bn = (
            request.form.get("name_bn", "").strip()
            or transliterate_name(name)
        )
    except ValueError:
        name_bn = name

    conn = get_db()

    try:
        cur = conn.execute("""
            INSERT INTO members(
                group_id,name,name_bn,phone_number
            )
            VALUES(?,?,?,?)
        """, (
            session["group_id"],
            name,
            name_bn,
            phone
        ))

        conn.commit()
        flash("সদস্য যোগ হয়েছে।")

        return redirect(
            url_for("member_detail", member_id=cur.lastrowid)
        )

    except sqlite3.Error:
        conn.rollback()
        flash("সদস্য যোগ করা যায়নি।")
        return redirect(url_for("members_page"))

    finally:
        conn.close()


# ---------------------------------
# SAVE TRANSACTION
# ---------------------------------

@app.route("/transactions/add", methods=["POST"])
@login_required
def add_transaction():
    gid = session["group_id"]
    mid = request.form.get("member_id", "")
    note = request.form.get("note", "").strip()

    entry_date = (
        request.form.get("entry_date")
        or today_local().isoformat()
    )

    try:
        date.fromisoformat(entry_date)
    except ValueError:
        flash("সঠিক তারিখ দিন।")
        return redirect(url_for("dashboard"))

    values = []

    for kind in ("savings", "principal", "interest"):
        raw = request.form.get(kind, "").strip()

        if raw:
            try:
                values.append((kind, money_to_paise(raw)))
            except ValueError as exc:
                flash(str(exc))

                return redirect(
                    url_for("collect", member_id=mid)
                    if mid.isdigit()
                    else url_for("dashboard")
                )

    if not values:
        flash("অন্তত একটি টাকার পরিচয় ও পরিমাণ দিন।")
        return redirect(url_for("dashboard"))

    conn = get_db()

    try:
        member = conn.execute("""
            SELECT id FROM members
            WHERE id=? AND group_id=? AND active=1
        """, (mid, gid)).fetchone()

        if not member:
            flash("সঠিক সদস্য নির্বাচন করুন।")
            return redirect(url_for("dashboard"))

        if any(kind == "principal" for kind, amount in values):
            received = conn.execute("""
                SELECT COALESCE(SUM(amount_paise),0)
                FROM member_loan_allocations
                WHERE group_id=? AND member_id=?
            """, (gid, mid)).fetchone()[0]

            paid = conn.execute("""
                SELECT COALESCE(SUM(amount_paise),0)
                FROM ledger_entries
                WHERE group_id=? AND member_id=?
                AND entry_type='principal'
            """, (gid, mid)).fetchone()[0]

            principal = next(
                amount for kind, amount in values
                if kind == "principal"
            )

            if principal > received - paid:
                flash("আসল জমা বাকি আসলের বেশি হতে পারে না।")
                return redirect(url_for("collect", member_id=mid))

        conn.execute("BEGIN")
        ids = []

        for kind, amount in values:
            cur = conn.execute("""
                INSERT INTO ledger_entries(
                    group_id,member_id,collector_id,entry_type,
                    amount_paise,note,entry_date,source
                )
                VALUES(?,?,?,?,?,?,?,'manual')
            """, (
                gid,
                mid,
                session["collector_id"],
                kind,
                amount,
                note,
                entry_date
            ))

            ids.append(cur.lastrowid)

        conn.commit()
        flash("লেনদেন সংরক্ষিত হয়েছে।")

        return redirect(
            url_for("receipt", entry_ids=",".join(map(str, ids)))
        )

    except sqlite3.Error:
        conn.rollback()
        flash("লেনদেন সংরক্ষণ হয়নি।")
        return redirect(url_for("dashboard"))

    finally:
        conn.close()


# ---------------------------------
# RECEIPT AND SMS
# ---------------------------------

@app.route("/receipt/<entry_ids>")
@login_required
def receipt(entry_ids):
    try:
        ids = [
            int(x) for x in entry_ids.split(",") if x
        ]
    except ValueError:
        abort(404)

    if not ids or len(ids) > 3:
        abort(404)

    conn = get_db()

    try:
        placeholders = ",".join("?" for _ in ids)

        rows = conn.execute(f"""
            SELECT e.*,
                   m.id AS member_id,
                   m.name,m.name_bn,m.phone_number,
                   c.name AS collector_name
            FROM ledger_entries e
            JOIN members m ON m.id=e.member_id
            JOIN collectors c ON c.id=e.collector_id
            WHERE e.group_id=?
            AND e.id IN ({placeholders})
        """, [session["group_id"]] + ids).fetchall()

        if (
            len(rows) != len(set(ids))
            or len({r["member_id"] for r in rows}) != 1
            or len({r["entry_date"] for r in rows}) != 1
        ):
            abort(404)

        member = rows[0]

        group = conn.execute("""
            SELECT * FROM groups WHERE id=?
        """, (session["group_id"],)).fetchone()

        # This message includes the personal history link
        # when PUBLIC_BASE_URL is configured.

        msg = make_receipt_message(group, member, rows)

        sms_url = (
            "sms:"
            + urllib.parse.quote(member["phone_number"], safe="+")
            + "?body="
            + urllib.parse.quote(msg)
        )

        ids_text = ",".join(map(str, ids))

        existing = conn.execute("""
            SELECT 1 FROM sms_history
            WHERE group_id=? AND ledger_entry_ids=?
        """, (
            session["group_id"], ids_text
        )).fetchone()

        if not existing:
            conn.execute("""
                INSERT INTO sms_history(
                    group_id,member_id,ledger_entry_ids,
                    phone_number,message,created_by
                )
                VALUES(?,?,?,?,?,?)
            """, (
                session["group_id"],
                member["member_id"],
                ids_text,
                member["phone_number"],
                msg,
                session["collector_id"]
            ))

        conn.commit()

        return render_template(
            "receipt.html",
            rows=rows,
            member=member,
            message=msg,
            sms_url=sms_url
        )

    finally:
        conn.close()


# ---------------------------------
# COLLECTOR MEMBER DETAIL
# ---------------------------------

@app.route("/members/<int:member_id>")
@login_required
def member_detail(member_id):
    conn = get_db()

    try:
        member = conn.execute("""
            SELECT * FROM members
            WHERE id=? AND group_id=?
        """, (
            member_id, session["group_id"]
        )).fetchone()

        if not member:
            abort(404)

        allocation = conn.execute("""
            SELECT COALESCE(SUM(amount_paise),0)
            FROM member_loan_allocations
            WHERE group_id=? AND member_id=?
        """, (
            session["group_id"], member_id
        )).fetchone()[0]

        totals = {}

        for kind in CATEGORIES:
            totals[kind] = conn.execute("""
                SELECT COALESCE(SUM(amount_paise),0)
                FROM ledger_entries
                WHERE group_id=? AND member_id=?
                AND entry_type=?
            """, (
                session["group_id"], member_id, kind
            )).fetchone()[0]

        history = conn.execute("""
            SELECT e.*,c.name AS collector_name
            FROM ledger_entries e
            JOIN collectors c ON c.id=e.collector_id
            WHERE e.group_id=? AND e.member_id=?
            ORDER BY e.entry_date DESC,e.id DESC
        """, (
            session["group_id"], member_id
        )).fetchall()

        monthly = conn.execute("""
            SELECT substr(entry_date,1,7) AS month,

                SUM(CASE WHEN entry_type='savings'
                    THEN amount_paise ELSE 0 END) AS savings,

                SUM(CASE WHEN entry_type='principal'
                    THEN amount_paise ELSE 0 END) AS principal,

                SUM(CASE WHEN entry_type='interest'
                    THEN amount_paise ELSE 0 END) AS interest

            FROM ledger_entries
            WHERE group_id=? AND member_id=?
            GROUP BY substr(entry_date,1,7)
            ORDER BY month DESC
        """, (
            session["group_id"], member_id
        )).fetchall()

        return render_template(
            "member_detail.html",
            member=member,
            allocation=allocation,
            principal_paid=totals["principal"],
            interest_paid=totals["interest"],
            savings=totals["savings"],
            principal_due=max(
                0, allocation - totals["principal"]
            ),
            history=history,
            monthly=monthly,
            categories=CATEGORIES
        )

    finally:
        conn.close()


# ---------------------------------
# PERSONAL MEMBER HISTORY PAGE
# ---------------------------------

@app.route("/personal-history/<token>")
def personal_history(token):
    try:
        data = history_signer.loads(
            token,
            max_age=60 * 60 * 24 * 90
        )

        gid = int(data["group_id"])
        mid = int(data["member_id"])

    except (BadSignature, ValueError, TypeError, KeyError):
        abort(404)

    conn = get_db()

    try:
        member = conn.execute("""
            SELECT * FROM members
            WHERE id=? AND group_id=? AND active=1
        """, (mid, gid)).fetchone()

        group = conn.execute("""
            SELECT * FROM groups WHERE id=?
        """, (gid,)).fetchone()

        if not member or not group:
            abort(404)

        monthly = conn.execute("""
            SELECT substr(entry_date,1,7) AS month,

                SUM(CASE WHEN entry_type='savings'
                    THEN amount_paise ELSE 0 END) AS savings,

                SUM(CASE WHEN entry_type='principal'
                    THEN amount_paise ELSE 0 END) AS principal,

                SUM(CASE WHEN entry_type='interest'
                    THEN amount_paise ELSE 0 END) AS interest

            FROM ledger_entries
            WHERE group_id=? AND member_id=?
            GROUP BY substr(entry_date,1,7)
            ORDER BY month DESC
        """, (gid, mid)).fetchall()

        allocation = conn.execute("""
            SELECT COALESCE(SUM(amount_paise),0)
            FROM member_loan_allocations
            WHERE group_id=? AND member_id=?
        """, (gid, mid)).fetchone()[0]

        savings = sum(r["savings"] for r in monthly)
        principal = sum(r["principal"] for r in monthly)
        interest = sum(r["interest"] for r in monthly)

        response = app.make_response(render_template_string("""
<!DOCTYPE html>
<html lang="bn">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ব্যক্তিগত হিসাব</title>

<style>
body {
    font-family: sans-serif;
    background: #f1f3f5;
    color: #18232b;
    margin: 0;
    padding: 16px;
    line-height: 1.7;
}
main {
    max-width: 600px;
    margin: auto;
}
section {
    background: white;
    padding: 18px;
    border-radius: 14px;
    margin-bottom: 14px;
    border: 1px solid #dce2e5;
}
h1 {
    font-size: 24px;
    margin: 0 0 8px;
}
h2 {
    font-size: 20px;
    margin: 0 0 8px;
}
h3 {
    font-size: 18px;
    margin: 0 0 8px;
}
p {
    margin: 5px 0;
}
small {
    color: #52636d;
}
</style>
</head>

<body>
<main>

<section>
<h1>{{ group.group_name|bn_group(group.group_name_bn) }}</h1>

<p>
সদস্য:
<strong>{{ member.name|bn_name(member.name_bn) }}</strong>
</p>

<small>আপনার ব্যক্তিগত হিসাব</small>
</section>

<section>
<h2>সর্বমোট হিসাব</h2>

<p>
মোট সঞ্চয়:
<strong>{{ bn_money(savings) }}</strong>
</p>

<p>
মোট ঋণ পেয়েছেন:
{{ bn_money(allocation) }}
</p>

<p>
মোট আসল পরিশোধ:
{{ bn_money(principal) }}
</p>

<p>
মোট সুদ পরিশোধ:
{{ bn_money(interest) }}
</p>

<p>
বাকি আসল:
<strong>{{ bn_money(due) }}</strong>
</p>
</section>

<section>
<h2>মাসভিত্তিক হিসাব</h2>

{% for row in monthly %}

<div style="border-bottom:1px solid #ddd;padding:12px 0">

<h3>{{ row.month|bn_month }}</h3>

<p>
সঞ্চয় জমা: {{ bn_money(row.savings) }}
</p>

<p>
ঋণের আসল পরিশোধ: {{ bn_money(row.principal) }}
</p>

<p>
ঋণের সুদ পরিশোধ: {{ bn_money(row.interest) }}
</p>

<p>
<strong>
মোট জমা:
{{ bn_money(row.savings + row.principal + row.interest) }}
</strong>
</p>

</div>

{% else %}

<p>এখনও কোনও জমার হিসাব নেই।</p>

{% endfor %}
</section>

<small>
এই লিংকটি ব্যক্তিগত। অন্য কাউকে দেবেন না।
</small>

</main>
</body>
</html>
        """,
            group=group,
            member=member,
            monthly=monthly,
            allocation=allocation,
            savings=savings,
            principal=principal,
            interest=interest,
            due=max(0, allocation - principal),
            bn_money=bn_money
        ))

        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Robots-Tag"] = "noindex, nofollow"

        return response

    finally:
        conn.close()


# ---------------------------------
# BANK LOANS
# ---------------------------------

@app.route("/bank-loans", methods=["GET", "POST"])
@login_required
def bank_loans():
    gid = session["group_id"]
    conn = get_db()

    try:
        if request.method == "POST":
            bank = request.form.get("bank_name", "").strip()
            ref = request.form.get("loan_reference", "").strip()

            borrowed = (
                request.form.get("borrowed_on")
                or today_local().isoformat()
            )

            try:
                amount = money_to_paise(
                    request.form.get("amount", "")
                )
            except ValueError as exc:
                flash(str(exc))
                return redirect(url_for("bank_loans"))

            if not bank:
                flash("ব্যাংকের নাম দিন।")
                return redirect(url_for("bank_loans"))

            conn.execute("""
                INSERT INTO bank_loans(
                    group_id,bank_name,loan_reference,
                    amount_paise,borrowed_on,note,created_by
                )
                VALUES(?,?,?,?,?,?,?)
            """, (
                gid,
                bank,
                ref,
                amount,
                borrowed,
                request.form.get("note", "").strip(),
                session["collector_id"]
            ))

            conn.commit()
            flash("ব্যাংক ঋণের তথ্য সংরক্ষিত হয়েছে।")
            return redirect(url_for("bank_loans"))

        loans = conn.execute("""
            SELECT * FROM bank_loans
            WHERE group_id=?
            ORDER BY borrowed_on DESC,id DESC
        """, (gid,)).fetchall()

        allocations = conn.execute("""
            SELECT a.*,m.name,m.name_bn,b.bank_name
            FROM member_loan_allocations a
            JOIN members m ON m.id=a.member_id
            JOIN bank_loans b ON b.id=a.bank_loan_id
            WHERE a.group_id=?
            ORDER BY a.id DESC
        """, (gid,)).fetchall()

        members = conn.execute("""
            SELECT * FROM members
            WHERE group_id=? AND active=1
            ORDER BY name
        """, (gid,)).fetchall()

        return render_template(
            "bank_loans.html",
            loans=loans,
            allocations=allocations,
            members=members
        )

    finally:
        conn.close()


@app.route("/bank-loans/allocate", methods=["POST"])
@login_required
def allocate_loan():
    gid = session["group_id"]
    conn = get_db()

    try:
        loan_id = int(request.form.get("bank_loan_id", "0"))
        member_id = int(request.form.get("member_id", "0"))

        amount = money_to_paise(
            request.form.get("amount", "")
        )

        on = (
            request.form.get("allocated_on")
            or today_local().isoformat()
        )

        loan = conn.execute("""
            SELECT * FROM bank_loans
            WHERE id=? AND group_id=?
        """, (loan_id, gid)).fetchone()

        member = conn.execute("""
            SELECT id FROM members
            WHERE id=? AND group_id=?
        """, (member_id, gid)).fetchone()

        if not loan or not member:
            raise ValueError("সঠিক ব্যাংক ঋণ ও সদস্য নির্বাচন করুন।")

        allocated = conn.execute("""
            SELECT COALESCE(SUM(amount_paise),0)
            FROM member_loan_allocations
            WHERE bank_loan_id=? AND group_id=?
        """, (loan_id, gid)).fetchone()[0]

        if allocated + amount > loan["amount_paise"]:
            raise ValueError(
                "সদস্যদের মধ্যে বরাদ্দ ব্যাংক ঋণের মোট পরিমাণের বেশি হতে পারে না।"
            )

        conn.execute("""
            INSERT INTO member_loan_allocations(
                group_id,bank_loan_id,member_id,
                amount_paise,allocated_on,note,created_by
            )
            VALUES(?,?,?,?,?,?,?)
        """, (
            gid,
            loan_id,
            member_id,
            amount,
            on,
            request.form.get("note", "").strip(),
            session["collector_id"]
        ))

        conn.commit()
        flash("সদস্যের ঋণ বরাদ্দ সংরক্ষিত হয়েছে।")

    except (ValueError, sqlite3.Error) as exc:
        conn.rollback()
        flash(str(exc) or "তথ্য সংরক্ষণ করা যায়নি।")

    finally:
        conn.close()

    return redirect(url_for("bank_loans"))


# ---------------------------------
# REPORTS
# ---------------------------------

@app.route("/reports")
@login_required
def reports():
    conn = get_db()

    try:
        rows = conn.execute("""
            SELECT substr(entry_date,1,7) AS month,
                   entry_type,
                   SUM(amount_paise) AS total
            FROM ledger_entries
            WHERE group_id=?
            GROUP BY month,entry_type
            ORDER BY month DESC
        """, (session["group_id"],)).fetchall()

        return render_template(
            "reports.html",
            rows=rows,
            categories=CATEGORIES
        )

    finally:
        conn.close()


# ---------------------------------
# RUN APPLICATION
# ---------------------------------

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )