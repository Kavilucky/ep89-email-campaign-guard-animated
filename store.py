#!/usr/bin/env python3
"""Хранилище кампаний: PostgreSQL для работы, память для тестов."""
import copy
import json


class MemoryStore:
    def __init__(self):
        self.campaigns, self.sends, self.events = {}, {}, []

    def campaign(self, cid):
        return copy.deepcopy(self.campaigns.get(cid))

    def save_campaign(self, cid, row):
        self.campaigns[cid] = copy.deepcopy(row)

    def reserve(self, cid, email, revision):
        if (cid, email) in self.sends:
            return False
        self.sends[(cid, email)] = {"status": "SENDING", "revision": revision, "detail": ""}
        return True

    def mark(self, cid, email, status, detail):
        self.sends.setdefault((cid, email), {"revision": ""}).update(status=status, detail=detail)

    def attempted(self, cid):
        return {email for c, email in self.sends if c == cid}

    def problems(self, cid):
        return [e for (c, e), v in self.sends.items()
                if c == cid and v["status"] != "SENT" and not v.get("reviewed")]

    def acknowledge(self, cid):
        for (c, _), v in self.sends.items():
            if c == cid and v["status"] != "SENT":
                v["reviewed"] = True

    def event(self, cid, kind, detail):
        self.events.append((cid, kind, detail))

    def active(self):
        return [c for c, r in self.campaigns.items() if r["state"] in ("APPROVED", "PILOT", "RELEASING")]


class PgStore:
    def __init__(self):
        import psycopg  # нужен только в контейнере
        self._connect = lambda: psycopg.connect(autocommit=True, connect_timeout=5)
        self.conn = self._connect()

    def _run(self, sql, *args):
        if self.conn.closed:  # база перезапускалась
            self.conn = self._connect()
        return self.conn.execute(sql, args)

    def _all(self, sql, *args):
        return self._run(sql, *args).fetchall()

    def campaign(self, cid):
        rows = self._all("SELECT data FROM campaigns WHERE campaign_id=%s", cid)
        return rows[0][0] if rows else None

    def save_campaign(self, cid, row):
        self._run(
            "INSERT INTO campaigns(campaign_id,state,data) VALUES(%s,%s,%s) "
            "ON CONFLICT(campaign_id) DO UPDATE SET state=EXCLUDED.state,data=EXCLUDED.data,updated_at=now()",
            cid, row["state"], json.dumps(row, ensure_ascii=False))

    def reserve(self, cid, email, revision):
        cur = self._run(
            "INSERT INTO sends(campaign_id,email,revision,status) VALUES(%s,%s,%s,'SENDING') "
            "ON CONFLICT(campaign_id,email) DO NOTHING", cid, email, revision)
        return cur.rowcount == 1

    def mark(self, cid, email, status, detail):
        self._run(
            "INSERT INTO sends(campaign_id,email,revision,status,detail) VALUES(%s,%s,'',%s,%s) "
            "ON CONFLICT(campaign_id,email) DO UPDATE SET status=EXCLUDED.status,detail=EXCLUDED.detail,updated_at=now()",
            cid, email, status, detail)

    def attempted(self, cid):
        return {r[0] for r in self._all("SELECT email FROM sends WHERE campaign_id=%s", cid)}

    def problems(self, cid):
        return [r[0] for r in self._all("SELECT email FROM sends WHERE campaign_id=%s AND status<>'SENT' AND NOT reviewed", cid)]

    def acknowledge(self, cid):
        self._run("UPDATE sends SET reviewed=true WHERE campaign_id=%s AND status<>'SENT'", cid)

    def event(self, cid, kind, detail):
        self._run("INSERT INTO events(campaign_id,kind,detail) VALUES(%s,%s,%s)", cid, kind, detail)

    def active(self):
        return [r[0] for r in self._all("SELECT campaign_id FROM campaigns WHERE state IN ('APPROVED','PILOT','RELEASING')")]
