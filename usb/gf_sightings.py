"""Persistent GF detail reads, independent of batch completion or search success."""
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import re
import sqlite3

DEFAULT_DB = Path(__file__).resolve().parent / "output/runs/history.sqlite3"


def connect(path=DEFAULT_DB):
    db=sqlite3.connect(path,timeout=20)
    try:
        if db.execute("PRAGMA journal_mode").fetchone()[0]!="wal":
            db.execute("PRAGMA journal_mode=WAL")
        db.execute("PRAGMA foreign_keys=ON")
        return db
    except Exception:
        db.close()
        raise


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS listing_sightings(
        event INTEGER PRIMARY KEY, code TEXT NOT NULL, checked_utc TEXT,
        source TEXT NOT NULL, card_key TEXT, title TEXT, city TEXT, year INTEGER,
        km INTEGER, price_yuan INTEGER, list_time TEXT)""")
    fields={r[1] for r in db.execute("PRAGMA table_info(listing_sightings)")}
    for field in ("published_at","updated_at"):
        if field not in fields:
            db.execute("ALTER TABLE listing_sightings ADD COLUMN "+field+" TEXT")
    db.execute("""CREATE INDEX IF NOT EXISTS sightings_by_number
                  ON listing_sightings(code,checked_utc,event)""")
    db.execute("CREATE INDEX IF NOT EXISTS sightings_by_card ON listing_sightings(card_key,code)")
    db.execute("""CREATE VIEW IF NOT EXISTS listing_numbers AS
        SELECT code, count(*) AS recorded_checks, min(checked_utc) AS first_check_utc,
        max(checked_utc) AS last_check_utc,
        (SELECT price_yuan FROM listing_sightings s WHERE s.code=h.code
         AND price_yuan IS NOT NULL ORDER BY checked_utc DESC,event DESC LIMIT 1) AS latest_price_yuan
        FROM listing_sightings h GROUP BY code""")


def insert(db,code,car,source,checked_utc,times=(None,None)):
    if not re.fullmatch(r"[0-9]{5,12}",code):
        raise ValueError("车源编号格式异常")
    values=(None,)*7
    if car is not None:
        # Keep only public car attributes. No detail XML, seller notes or contact data.
        key=replace(car,code="",occurrence="").key()
        price=int(Decimal(str(car.price))*10000) if car.price is not None else None
        values=(key,car.title,car.city,car.year,car.km,price,car.timestamp or None)
    db.execute("""INSERT INTO listing_sightings
        (code,checked_utc,source,card_key,title,city,year,km,price_yuan,list_time,published_at,updated_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",(code,checked_utc,source,*values,*times))


def save(path,code,car,source,times=(None,None)):
    # Commit before Back, before looking for another match and before closing ADB.
    try:
        path=Path(path)
        path.parent.mkdir(exist_ok=True,parents=True)
        with closing(connect(path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            setup(db)
            insert(db,code,car,source,datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),times)
            from gf_availability import detail
            detail(db,code,car)
    except (OSError,sqlite3.Error) as exc:
        raise RuntimeError(f"读到车源编号 {code}，本机写入失败，已停止，请检查数据库") from exc


def save_colors(path,code,car,colors):
    """Commit detail evidence before Back, even if a later card interrupts the scan."""
    from gf_availability import exists,remember_colors,stamp
    with closing(connect(path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS gf_detail_colors(
            code TEXT PRIMARY KEY,body TEXT,interior TEXT)""")
        db.execute("""INSERT INTO gf_detail_colors VALUES (?,?,?)
            ON CONFLICT(code) DO UPDATE SET
            body=coalesce(nullif(excluded.body,''),body),
            interior=coalesce(nullif(excluded.interior,''),interior)""",
            (code,colors.get("body",""),colors.get("interior","")))
        if exists(db):
            row=db.execute("SELECT id FROM gf_stock WHERE code=?",(code,)).fetchone()
            if row:
                remember_colors(db,row[0],replace(car,**colors),stamp())


def card_candidates(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='listing_sightings'").fetchone():
        yield from db.execute("""SELECT card_key,code FROM listing_sightings
            WHERE card_key IS NOT NULL GROUP BY card_key,code ORDER BY max(event) DESC""")


def timing(db):
    """Use a verified detail pair only. Do not infer identity from identical times."""
    if "updated_at" not in {r[1] for r in db.execute("PRAGMA table_info(listing_sightings)")}:
        return {}
    return {(code,pub):updated for code,pub,updated in db.execute("""
        SELECT code,published_at,max(updated_at) FROM listing_sightings
        WHERE published_at IS NOT NULL AND updated_at>=published_at
        AND (list_time=published_at OR list_time=updated_at)
        GROUP BY code,published_at""")}


def publication_order(filters):
    fields=filters.split()
    return "最新发布" in fields or ("新到" in fields and "重置" in fields and "筛选" in fields)


def follow_time(times,code,candidates,stamp):
    codes=[code] if code else list(set(candidates))
    if len(codes)==1:
        updated=times.get((codes[0],stamp))
        if updated and updated>stamp:
            return codes[0],updated
    return code,stamp
