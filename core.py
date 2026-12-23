#!/usr/bin/env python3
"""Правила шлюза рассылки без сети и базы: версия письма, сверка цен, порция пилота."""
import hashlib
import json
import math
import re
from decimal import Decimal, InvalidOperation

EMAIL_RX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
URL_RX = re.compile(r"https?://[^\s<>\"')\]]+")
AMOUNT_RX = re.compile(r"(?<![\d.,])(\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,](\d{1,2}))?\s*"
                       r"(?:₽|рубл(?:ей|я|ь)|руб\.?|р\.|RUB)(?![A-Za-zА-Яа-я])", re.I)
SPACES_RX = re.compile(r"\s")


def money(value):
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        raise ValueError(f"не число: {value!r}") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError(f"недопустимая цена: {value!r}")
    return amount.quantize(Decimal("0.01"))


def amounts_in_text(text):
    """Все суммы в рублях, найденные в тексте письма."""
    return [money(SPACES_RX.sub("", whole) + "." + (frac or "0")) for whole, frac in AMOUNT_RX.findall(text)]


def links_in_text(text):
    seen = []
    for url in URL_RX.findall(text):
        url = url.rstrip(".,;:!?")
        if url not in seen:
            seen.append(url)
    return seen


def audience(recipients):
    """Только адреса с явным согласием, без повторов, в стабильном порядке."""
    result = set()
    for row in recipients:
        email = str(row.get("email", "")).strip().lower()
        if not EMAIL_RX.match(email):
            raise ValueError(f"неверный адрес: {email!r}")
        if row.get("consent") is True:
            result.add(email)
    return sorted(result)


def validate_draft(draft):
    if not isinstance(draft, dict):
        raise ValueError("черновик должен быть объектом JSON")
    for key in ("campaign_id", "subject", "body"):
        if not isinstance(draft.get(key), str) or not draft[key].strip():
            raise ValueError(f"пустое поле {key}")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", draft["campaign_id"]):
        raise ValueError("campaign_id: латиница, цифры, _ и -, до 40 символов")
    if "\n" in draft["subject"] or "\r" in draft["subject"]:
        raise ValueError("тема письма в одну строку")
    if not isinstance(draft.get("items"), list) or not isinstance(draft.get("recipients"), list):
        raise ValueError("items и recipients должны быть списками")
    if not all(isinstance(i, dict) and "sku" in i and "price" in i for i in draft["items"]):
        raise ValueError("каждый элемент items: объект с sku и price")
    if not all(isinstance(r, dict) for r in draft["recipients"]):
        raise ValueError("каждый получатель: объект с email и consent")
    if not audience(draft["recipients"]):
        raise ValueError("нет ни одного получателя с согласием")


def revision_hash(draft):
    """Любая правка темы, текста, цен или списка даёт новую версию."""
    frozen = {
        "campaign_id": draft["campaign_id"],
        "subject": draft["subject"],
        "body": draft["body"],
        "items": sorted((str(i["sku"]), str(money(i["price"]))) for i in draft["items"]),
        "recipients": audience(draft["recipients"]),
    }
    return hashlib.sha256(json.dumps(frozen, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def check_prices(draft, pricelist):
    """Заявленные цены и все суммы в тексте должны совпадать с согласованным прайсом."""
    errors = []
    approved = set()
    text = draft["subject"] + "\n" + draft["body"]
    in_text = amounts_in_text(text)
    if in_text and not draft["items"]:
        errors.append("в письме есть суммы, но items пуст")
    for item in draft["items"]:
        sku = str(item["sku"])
        if sku not in pricelist:
            errors.append(f"товара {sku} нет в прайсе")
            continue
        expected, actual = money(pricelist[sku]), money(item["price"])
        approved.add(expected)
        if expected != actual:
            errors.append(f"{sku}: в черновике {actual}, в прайсе {expected}")
        elif actual not in in_text:
            errors.append(f"{sku}: цены {actual} нет в тексте письма")
    for amount in in_text:
        if draft["items"] and amount not in approved:
            errors.append(f"в тексте сумма {amount}, которой нет в прайсе выбранных товаров")
    return errors


def pilot_batch(campaign_id, emails, percent=5):
    """Детерминированная тестовая порция: не меньше одного адреса."""
    if not 1 <= percent <= 50:
        raise ValueError("percent от 1 до 50")
    size = max(1, math.ceil(len(emails) * percent / 100))
    order = sorted(emails, key=lambda e: hashlib.sha256(f"{campaign_id}:{e}".encode()).hexdigest())
    return order[:size]
