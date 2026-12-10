"""Per-request image accounting and ownership-scoped reporting."""

from datetime import date
from decimal import Decimal
import re
import json

from accounts import RuleError


CURRENCIES = {"CNY": "人民币（CNY）", "USD": "美元（USD）"}
MONEY = re.compile(r"[0-9]{1,8}(?:\.[0-9]{1,6})?")
PAGE_SIZE = 50


def initialize(db):
    columns = {row["name"] for row in db.execute("PRAGMA table_info(image_calls)")}
    for name, datatype in (("amount", "TEXT"), ("currency", "TEXT"), ("price_source", "TEXT"),
                           ("operation", "TEXT"), ("simulated", "INTEGER"),("usage","TEXT")):
        if name not in columns:
            db.execute(f"ALTER TABLE image_calls ADD COLUMN {name} {datatype}")
    db.execute("CREATE INDEX IF NOT EXISTS image_calls_by_date ON image_calls(dispatched_at)")


def price(value):
    value = str(value)
    return format(Decimal(value), "f") if MONEY.fullmatch(value) else None


def service_price(payload):
    # Supported explicit money objects, with both an amount and ISO currency.
    usage = payload.get("usage")
    candidates = (payload.get("cost"), usage.get("cost") if isinstance(usage, dict) else None)
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        currency = candidate.get("currency")
        amount = price(candidate.get("amount"))
        if amount is not None and isinstance(currency, str) and currency in CURRENCIES:
            return amount, currency
    return None


def record_dispatch(db, job, operation):
    db.execute("""INSERT INTO image_calls(job_id,attempt,outcome,currency,price_source,operation,simulated)
                  VALUES(?,?,'dispatching',?,'unknown',?,?)""",
               (job["id"], job["attempts"], job["estimate_currency"] or None, operation, job["mode"] == "local"))


def finish(db, job, outcome, status, actual=None, usage=None):
    amount = None
    currency = job["estimate_currency"] or None
    source = "unknown"
    if outcome == "completed":
        operation = db.execute("SELECT operation FROM image_calls WHERE job_id=? AND attempt=?",
                               (job["id"], job["attempts"])).fetchone()
        if operation is None:
            return
        configured = job["estimate_price"] if operation[0] == "generation" else job["edit_price"]
        if actual is not None:
            amount, currency = actual
            source = "actual"
        elif configured and currency:
            amount, source = configured, "estimate"
    db.execute("""UPDATE image_calls SET outcome=?,http_status=?,amount=?,currency=?,price_source=?,usage=?
                  WHERE job_id=? AND attempt=?""",
               (outcome, status, amount, currency, source, json.dumps(usage) if usage else None, job["id"], job["attempts"]))


def filters(params):
    values = {key: params.get(key, [""])[0] for key in ("project", "model", "start", "end", "page")}
    if values["project"] and not re.fullmatch(r"[1-9][0-9]{0,17}", values["project"]):
        raise RuleError("请选择有效的项目。")
    for field in ("start", "end"):
        raw = values[field]
        if raw:
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", raw):
                    raise ValueError
                date.fromisoformat(raw)
            except ValueError:
                raise RuleError("日期请使用有效的年、月、日。") from None
    if values["start"] and values["end"] and values["start"] > values["end"]:
        raise RuleError("开始日期不能晚于结束日期。")
    if len(values["model"]) > 160:
        raise RuleError("模型名称太长。")
    values["page"] = max(1, int(values["page"])) if re.fullmatch(r"[0-9]{1,6}", values["page"]) else 1
    return values


MODEL = "CASE WHEN s.mode='local' THEN 'FRAME 本地模拟' ELSE s.model END"
TABLES = """ FROM image_calls c JOIN image_jobs j ON j.id=c.job_id
    JOIN image_batches b ON b.id=j.batch_id JOIN image_settings s ON s.id=b.settings_id
    JOIN creation_requests r ON r.id=b.id JOIN projects p ON p.id=r.project_id JOIN users u ON u.id=p.owner_id """


def report(db, user, values):
    owner_scope = "" if user["role"] == "admin" else "WHERE p.owner_id=?"
    owner_values = () if user["role"] == "admin" else (user["id"],)
    projects = db.execute(f"""SELECT p.id,p.title,u.username FROM projects p JOIN users u ON u.id=p.owner_id
                             {owner_scope} ORDER BY p.title,p.id""", owner_values).fetchall()
    if values["project"] and int(values["project"]) not in {row["id"] for row in projects}:
        raise RuleError("权限不足。只能查看自己项目的费用。", 403)
    conditions = [] if not owner_scope else ["p.owner_id=?"]
    args = list(owner_values)
    for key, clause in (("project", "p.id=?"), ("model", MODEL+"=?"),
                        ("start", "date(c.dispatched_at,'localtime')>=?"),
                        ("end", "date(c.dispatched_at,'localtime')<=?")):
        if values[key]:
            conditions.append(clause)
            args.append(values[key])
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    models = [row[0] for row in db.execute(f"SELECT DISTINCT {MODEL} {TABLES} {owner_scope} ORDER BY 1", owner_values)]
    totals, unknown, count = {}, 0, 0
    sums = db.execute(f"""SELECT c.simulated,c.currency,c.amount,count(*) AS total {TABLES}{where}
                         GROUP BY c.simulated,c.currency,c.amount""", args)
    for row in sums:
        count += row["total"]
        if row["amount"] is None or row["currency"] is None:
            unknown += row["total"]
        else:
            key = bool(row["simulated"]), row["currency"]
            totals[key] = totals.get(key, Decimal(0)) + Decimal(row["amount"]) * row["total"]
    entries = db.execute(f"""
        SELECT c.*,p.title,u.username,{MODEL} AS model,
               datetime(c.dispatched_at,'localtime') AS local_time
        {TABLES}{where}
        ORDER BY c.dispatched_at DESC,c.rowid DESC LIMIT ? OFFSET ?
    """, (*args, PAGE_SIZE, (values["page"]-1)*PAGE_SIZE)).fetchall()
    return entries, projects, models, totals, unknown, count
