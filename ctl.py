#!/usr/bin/env python3
"""Команды внутри контейнера: check ФАЙЛ | approve ID CHECK_ID | tick | status ID | stop ID | bounce ID АДРЕС."""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path


def call(path, body):
    req = urllib.request.Request("http://127.0.0.1:8080" + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": "Bearer " + os.environ["GUARD_API_TOKEN"]})
    try:
        with urllib.request.urlopen(req, timeout=300) as res:
            return json.load(res)
    except urllib.error.HTTPError as err:
        return json.load(err)


def main(args):
    command, rest = args[0] if args else "", args[1:]
    if command == "check" and rest:
        result = call("/check", json.loads(Path(rest[0]).read_text(encoding="utf-8")))
    elif command == "approve" and len(rest) == 2:
        result = call("/approve", {"campaign_id": rest[0], "check_id": rest[1]})
    elif command == "bounce" and len(rest) == 2:
        result = call("/delivery-error", {"campaign_id": rest[0], "email": rest[1], "detail": "возврат письма"})
    elif command == "tick":
        result = call("/tick", {})
    elif command in ("status", "stop") and rest:
        result = call("/" + command, {"campaign_id": rest[0]})
    else:
        raise SystemExit(__doc__)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
