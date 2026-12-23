#!/usr/bin/env python3
"""Ход кампании: проверка -> одобрение человеком -> пилот -> пауза -> остальным, один раз каждому."""
import core

# CHECKED / BLOCKED  -> APPROVED -> PILOT -> RELEASING -> DONE; из любого шага отправки возможен STOPPED.


class Engine:
    def __init__(self, store, pricelist, allowed_hosts, send, check_link, typos=None,
                 percent=5, wait_seconds=600, batch=50, live=True):
        self.store, self.pricelist, self.allowed_hosts = store, pricelist, allowed_hosts
        self.send, self.check_link, self.typos = send, check_link, typos
        self.percent, self.wait_seconds, self.batch, self.live = percent, wait_seconds, batch, live

    def ledger(self, cid):
        """Учебный прогон ведёт свой журнал и не «тратит» адреса боевой рассылки."""
        return cid if self.live else "dry-run/" + cid

    # --- проверка и решение человека -----------------------------------------
    def check(self, draft):
        core.validate_draft(draft)
        cid, revision = draft["campaign_id"], core.revision_hash(draft)
        current = self.store.campaign(cid)
        if current and current["state"] in ("PILOT", "RELEASING"):
            raise ValueError("идёт отправка: сначала остановите кампанию (STOP)")
        errors = core.check_prices(draft, self.pricelist)
        links = core.links_in_text(draft["body"])
        for url in links:
            ok, why = self.check_link(url, self.allowed_hosts)
            if not ok:
                errors.append(f"ссылка {url}: {why}")
        warnings = []
        if self.typos:
            found = self.typos(draft["subject"] + "\n" + draft["body"])
            if found is None:
                warnings.append("опечатки: модель недоступна, не проверено")
            else:
                warnings += [f"возможная опечатка: {w}" for w in found]
        report = {
            "campaign_id": cid, "revision": revision, "check_id": revision[:12],
            "state": "BLOCKED" if errors else "CHECKED", "errors": errors, "warnings": warnings,
            "recipients": len(core.audience(draft["recipients"])), "links": links,
        }
        self.store.save_campaign(cid, {"state": report["state"], "draft": draft, "report": report,
                                       "pilot_at": None, "reason": None})
        self.store.event(cid, "check", report["state"])
        return report

    def approve(self, cid, check_id):
        row = self._row(cid)
        if row["state"] != "CHECKED" or row["report"]["check_id"] != check_id:
            raise ValueError("одобрить можно только текущую проверенную версию без ошибок")
        # Одобрение после остановки: человек разобрал прошлые сбои. Этим адресам повтора всё равно не будет.
        self.store.acknowledge(self.ledger(cid))
        self._state(cid, row, "APPROVED")

    def reject(self, cid, check_id):
        row = self._row(cid)
        if row["report"]["check_id"] != check_id or row["state"] not in ("CHECKED", "APPROVED"):
            raise ValueError("версия уже сменилась или отправка началась")
        self._state(cid, row, "BLOCKED", "отправлено на исправление")

    def stop(self, cid, reason):
        row = self._row(cid)
        if row["state"] != "DONE":
            self._state(cid, row, "STOPPED", reason)

    # --- отправка -------------------------------------------------------------
    def tick(self, cid, now):
        row = self._row(cid)
        if row["state"] == "APPROVED":
            targets = core.pilot_batch(cid, self._unsent(cid, row), self.percent)
            row["pilot_at"] = now
            self._state(cid, row, "PILOT")
            self._deliver(cid, row, targets)
        elif row["state"] == "PILOT":
            if now - row["pilot_at"] < self.wait_seconds:
                return row["state"]
            bad = [u for u in row["report"]["links"] if not self.check_link(u, self.allowed_hosts)[0]]
            if bad:
                self._state(cid, row, "STOPPED", f"после пилота не открывается {bad[0]}")
            elif self.store.problems(self.ledger(cid)):
                self._state(cid, row, "STOPPED", "в пилоте есть ошибки доставки")
            else:
                self._state(cid, row, "RELEASING")
                self._release(cid, row)
        elif row["state"] == "RELEASING":
            self._release(cid, row)
        return self._row(cid)["state"]

    def delivery_error(self, cid, email, detail):
        """Отказ или возврат от почтового провайдера: сразу стоп."""
        self._row(cid)
        self.store.mark(self.ledger(cid), email.strip().lower(), "FAILED", detail[:200])
        self.stop(cid, "провайдер сообщил об ошибке доставки")

    def _unsent(self, cid, row):
        tried = self.store.attempted(self.ledger(cid))
        return [e for e in core.audience(row["draft"]["recipients"]) if e not in tried]

    def _release(self, cid, row):
        if self.store.problems(self.ledger(cid)):  # например, бронь без результата после перезапуска
            self._state(cid, row, "STOPPED", "есть письма с неизвестным исходом")
            return
        rest = self._unsent(cid, row)
        self._deliver(cid, row, rest[:self.batch])
        if self._row(cid)["state"] == "RELEASING" and len(rest) <= self.batch:
            self._state(cid, self._row(cid), "DONE")

    def _deliver(self, cid, row, targets):
        draft, revision = row["draft"], row["report"]["revision"]
        for email in targets:
            if self._row(cid)["state"] == "STOPPED":
                return
            # Бронь адреса ДО отправки: повторный запуск не отправит второе письмо.
            if not self.store.reserve(self.ledger(cid), email, revision):
                continue
            try:
                self.send(email, draft["subject"], draft["body"], f"{cid}.{revision[:12]}")
            except Exception as exc:  # исход неизвестен: не повторяем сами, решает человек
                self.store.mark(self.ledger(cid), email, "UNKNOWN", type(exc).__name__)
                self._state(cid, self._row(cid), "STOPPED", "сбой отправки")
                return
            self.store.mark(self.ledger(cid), email, "SENT", "")

    def _row(self, cid):
        row = self.store.campaign(cid)
        if not row:
            raise ValueError(f"нет кампании {cid}")
        return row

    def _state(self, cid, row, state, reason=None):
        row.update(state=state, reason=reason)
        self.store.save_campaign(cid, row)
        self.store.event(cid, "state", state if not reason else f"{state}: {reason}")
