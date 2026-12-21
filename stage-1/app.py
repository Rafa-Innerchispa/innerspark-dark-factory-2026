#!/usr/bin/env python3
"""Small, dependency-free HTTP implementation of Exposure Stage 1."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
VERSION_RE = re.compile(r"^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$")
TOKEN_RE = re.compile(r"^Bearer ([^ ]+)$")


class BadInput(Exception):
    pass


def err(code: str, message: str = "request rejected") -> tuple[int, dict]:
    return code_status(code), {"error": {"code": code, "message": message}}


def code_status(code: str) -> int:
    return {"unauthenticated": 401, "forbidden": 403, "not_found": 404,
            "already_released": 409, "already_exists": 409,
            "already_exploited": 409, "already_planned": 409,
            "token_taken": 409, "idempotency_key_reuse": 409,
            "stale_time": 409, "unknown_release": 409,
            "validation_failed": 422}.get(code, 400)


def is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def json_copy(v):
    return json.loads(json.dumps(v, separators=(",", ":"), sort_keys=True))


def version(v: str) -> tuple[int, int, int]:
    if not isinstance(v, str) or not VERSION_RE.fullmatch(v):
        raise BadInput("invalid version")
    return tuple(int(x) for x in v.split("."))


def valid_id(v: str) -> bool:
    return isinstance(v, str) and bool(ID_RE.fullmatch(v))


def valid_package(v: str) -> bool:
    return isinstance(v, str) and bool(PACKAGE_RE.fullmatch(v))


def valid_nonempty(v) -> bool:
    return isinstance(v, str) and bool(v)


def inside(v: str, ranges: list[dict]) -> bool:
    vv = version(v)
    for r in ranges:
        lo = version(r["introduced"]) if r["introduced"] is not None else None
        hi = version(r["fixed"]) if r["fixed"] is not None else None
        if (lo is None or vv >= lo) and (hi is None or vv < hi):
            return True
    return False


def fix_by(opened: int, severity: int) -> int:
    return opened + (7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180)


def exact(obj: dict, fields: set[str]) -> None:
    if not isinstance(obj, dict) or set(obj) != fields:
        raise BadInput("unexpected fields")


def range_obj(r) -> dict:
    exact(r, {"introduced", "fixed"})
    if r["introduced"] is not None:
        version(r["introduced"])
    if r["fixed"] is not None:
        version(r["fixed"])
    if r["introduced"] is not None and r["fixed"] is not None and version(r["introduced"]) >= version(r["fixed"]):
        raise BadInput("invalid range")
    return {"introduced": r["introduced"], "fixed": r["fixed"]}


def reset_state(body: dict, producer: str) -> dict:
    exact(body, {"teams", "deployments", "feed_token", "scanner_token", "ops_token"})
    if not isinstance(body["teams"], list) or not isinstance(body["deployments"], list):
        raise BadInput("lists required")
    if not all(valid_nonempty(x) for x in (body["feed_token"], body["scanner_token"], body["ops_token"])):
        raise BadInput("token required")
    teams = {}
    tokens = {}
    used = set()
    for row in body["teams"]:
        exact(row, {"team_id", "token"})
        if not valid_id(row["team_id"]) or not valid_nonempty(row["token"]):
            raise BadInput("invalid team")
        if row["team_id"] in teams or row["token"] in used:
            raise BadInput("duplicate")
        teams[row["team_id"]] = {"team_id": row["team_id"], "token": row["token"]}
        tokens[row["token"]] = {"caller": "team:" + row["team_id"], "kind": "team", "team_id": row["team_id"]}
        used.add(row["token"])
    deployments = {}
    for row in body["deployments"]:
        exact(row, {"deployment_id", "team_id", "criticality", "windows"})
        if not valid_id(row["deployment_id"]) or row["deployment_id"] in deployments:
            raise BadInput("invalid deployment")
        if row["team_id"] not in teams or not is_int(row["criticality"]) or not 1 <= row["criticality"] <= 5:
            raise BadInput("invalid deployment")
        if not isinstance(row["windows"], list) or not row["windows"] or len(set(row["windows"])) != len(row["windows"]):
            raise BadInput("invalid windows")
        if not all(is_int(x) and 0 <= x <= 6 for x in row["windows"]):
            raise BadInput("invalid windows")
        deployments[row["deployment_id"]] = {
            "deployment_id": row["deployment_id"], "team_id": row["team_id"],
            "criticality": row["criticality"], "windows": list(row["windows"]),
            "packages": {}, "last_scan_day": None,
            "changes": [{"day": 0, "criticality": row["criticality"], "windows": list(row["windows"])}],
            "scans": [],
        }
    for role, token in (("feed", body["feed_token"]), ("scanner", body["scanner_token"]), ("ops", body["ops_token"])):
        if token in used:
            raise BadInput("duplicate token")
        tokens[token] = {"caller": role, "kind": role}
        used.add(token)
    return {
        "producer": producer, "teams": teams, "deployments": deployments,
        "tokens": tokens, "used_tokens": sorted(used), "releases": {},
        "advisories": {}, "open_exposures": {}, "exposure_events": [],
        "plans": {}, "highest_day": 0, "idempotency": {},
    }


class Exposure:
    def __init__(self, path: str):
        self.path = path
        self.producer_path = path + ".producer"
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(self.producer_path):
            with open(self.producer_path, "r", encoding="utf-8") as f:
                self.producer = f.read().strip()
        else:
            self.producer = secrets.token_hex(24)
            tmp = self.producer_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(self.producer)
            os.replace(tmp, self.producer_path)
        self.lock = threading.RLock()
        self.state = self._load()

    def _load(self) -> dict:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                state = json.load(f)
            if state.get("producer") != self.producer:
                raise ValueError
            return state
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return reset_state({"teams": [], "deployments": [], "feed_token": "feed", "scanner_token": "scanner", "ops_token": "ops"}, self.producer)

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.state, f, separators=(",", ":"), sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def response(self, status: int, body: dict | None = None) -> tuple[int, dict | None]:
        return status, body

    def auth(self, headers, allowed: set[str] | None = None):
        raw = headers.get("Authorization")
        m = TOKEN_RE.fullmatch(raw or "")
        if not m or m.group(1) not in self.state["tokens"]:
            return None, err("unauthenticated", "missing or unknown token")
        caller = self.state["tokens"][m.group(1)]["caller"]
        role = caller.split(":", 1)[0]
        if allowed is not None and role not in allowed:
            return None, err("forbidden", "caller is not allowed")
        return caller, None

    def path_id(self, value: str) -> str:
        if not valid_id(value):
            raise BadInput("invalid id")
        return value

    def body(self, handler) -> dict:
        raw_len = handler.headers.get("Content-Length")
        try:
            n = int(raw_len or "0")
            raw = handler.rfile.read(n)
            obj = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, json.JSONDecodeError):
            raise BadInput("malformed JSON")
        if not isinstance(obj, dict):
            raise BadInput("object required")
        return obj

    def key(self, headers) -> str:
        k = headers.get("Idempotency-Key")
        if not isinstance(k, str) or not 1 <= len(k) <= 200:
            raise BadInput("invalid idempotency key")
        return k

    def idem_start(self, caller, key, method, path, body):
        records = self.state.setdefault("idempotency", {}).setdefault(caller, {})
        digest = json.dumps(body, separators=(",", ":"), sort_keys=True)
        prior = records.get(key)
        if prior is not None:
            if prior["method"] == method and prior["path"] == path and prior["body"] == digest:
                return prior["status"], prior["response"], True
            return err("idempotency_key_reuse", "key was used for another request")[0], err("idempotency_key_reuse", "key was used for another request")[1], True
        return None

    def idem_finish(self, caller, key, method, path, body, answer):
        status, payload = answer
        self.state.setdefault("idempotency", {}).setdefault(caller, {})[key] = {
            "method": method, "path": path,
            "body": json.dumps(body, separators=(",", ":"), sort_keys=True),
            "status": status, "response": payload,
        }
        self.save()
        return answer

    def stale(self, day: int) -> bool:
        return day < self.state["highest_day"]

    def accept_day(self, day: int) -> None:
        if day > self.state["highest_day"]:
            self.state["highest_day"] = day

    def validate_day(self, body: dict) -> int:
        if "day" not in body or not is_int(body["day"]) or body["day"] < 0:
            raise BadInput("invalid day")
        return body["day"]

    def ranges(self, rs) -> list[dict]:
        if not isinstance(rs, list) or not 1 <= len(rs) <= 10:
            raise BadInput("invalid ranges")
        return [range_obj(r) for r in rs]

    def attr_at(self, dep: dict, day: int) -> tuple[int, list[int]]:
        selected = dep["changes"][0]
        for row in dep["changes"]:
            if row["day"] <= day and row["day"] >= selected["day"]:
                selected = row
        return selected["criticality"], selected["windows"]

    def reconcile(self, day: int, only: str | None = None) -> None:
        deps = [only] if only is not None else list(self.state["deployments"])
        for did in deps:
            dep = self.state["deployments"].get(did)
            if dep is None:
                continue
            held = {}
            for aid, adv in self.state["advisories"].items():
                running = dep["packages"].get(adv["package"])
                if running is not None and inside(running, adv["ranges"]):
                    held[aid] = running
            for key in list(self.state["open_exposures"]):
                if key.startswith(did + "\x00") and key.split("\x00", 1)[1] not in held:
                    aid = key.split("\x00", 1)[1]
                    for event in reversed(self.state["exposure_events"]):
                        if event["deployment_id"] == did and event["advisory_id"] == aid and event.get("closed_day") is None:
                            event["closed_day"] = day
                            break
                    del self.state["open_exposures"][key]
            for aid, running in held.items():
                key = did + "\x00" + aid
                if key in self.state["open_exposures"]:
                    self.state["open_exposures"][key]["version"] = running
                else:
                    row = {"deployment_id": did, "advisory_id": aid, "package": self.state["advisories"][aid]["package"],
                           "version": running, "opened_day": day}
                    self.state["open_exposures"][key] = row
                    self.state["exposure_events"].append({**row, "closed_day": None})

    def exposure_rows(self, deployment_filter=None):
        rows = []
        now = self.state["highest_day"]
        for row in self.state["open_exposures"].values():
            if deployment_filter is not None and row["deployment_id"] != deployment_filter:
                continue
            adv = self.state["advisories"][row["advisory_id"]]
            due = fix_by(row["opened_day"], adv["severity"])
            rows.append({"deployment_id": row["deployment_id"], "advisory_id": row["advisory_id"],
                         "package": row["package"], "version": row["version"],
                         "opened_day": row["opened_day"], "fix_by": due,
                         "exploited": adv["exploited_day"] is not None,
                         "overdue": now > due})
        return sorted(rows, key=lambda x: (x["deployment_id"], x["advisory_id"]))

    def deployment_json(self, dep: dict) -> dict:
        return {"deployment_id": dep["deployment_id"], "team_id": dep["team_id"],
                "criticality": dep["criticality"], "windows": list(dep["windows"]),
                "packages": [{"package": p, "version": v} for p, v in sorted(dep["packages"].items())],
                "last_scan_day": dep["last_scan_day"]}

    def finish_mutation(self, caller, key, method, path, body, status, payload, day=None):
        if status in (200, 201) and day is not None:
            self.accept_day(day)
        return self.idem_finish(caller, key, method, path, body, (status, payload))

    def reset(self, body):
        self.state = reset_state(body, self.producer)
        self.save()

    def import_state(self, doc):
        if not isinstance(doc, dict) or doc.get("format") != "exposure-stage1-v1":
            raise BadInput("foreign export")
        state = doc.get("state")
        if not isinstance(state, dict) or not isinstance(doc.get("signature"), str):
            raise BadInput("invalid export")
        canonical = json.dumps(state, separators=(",", ":"), sort_keys=True)
        expected = hashlib.sha256((self.producer + canonical).encode()).hexdigest()
        if not secrets.compare_digest(doc["signature"], expected):
            raise BadInput("foreign export")
        required = {"teams", "deployments", "tokens", "used_tokens", "releases", "advisories", "open_exposures", "exposure_events", "plans", "highest_day", "idempotency"}
        if not required.issubset(state):
            raise BadInput("invalid export")
        if not is_int(state["highest_day"]) or state["highest_day"] < 0:
            raise BadInput("invalid export")
        restored = json_copy(state)
        restored["producer"] = self.producer
        self.state = restored
        self.save()

    def export(self):
        state = json_copy(self.state)
        state.pop("producer", None)
        canonical = json.dumps(state, separators=(",", ":"), sort_keys=True)
        return {"format": "exposure-stage1-v1", "signature": hashlib.sha256((self.producer + canonical).encode()).hexdigest(), "state": state}

    def validate_route_body(self, path, special, body):
        """Validate the complete request shape before idempotency lookup.

        The contract deliberately puts body validation before repeated-key handling;
        keeping this side-effect-free pass separate makes that ordering explicit.
        """
        if path == "/releases":
            exact(body, {"package", "version", "day"})
            if not valid_package(body["package"]): raise BadInput("invalid package")
            version(body["version"]); self.validate_day(body); return
        if path == "/advisories":
            exact(body, {"advisory_id", "package", "ranges", "severity", "likelihood", "day"})
            self.path_id(body["advisory_id"])
            if not valid_package(body["package"]): raise BadInput("invalid package")
            self.ranges(body["ranges"])
            if not is_int(body["severity"]) or not 0 <= body["severity"] <= 100 or not is_int(body["likelihood"]) or not 0 <= body["likelihood"] <= 1000: raise BadInput("invalid severity")
            self.validate_day(body); return
        if special == "exploited":
            exact(body, {"day"}); self.validate_day(body); return
        if special == "scans":
            exact(body, {"day", "packages"}); self.validate_day(body)
            if not isinstance(body["packages"], list): raise BadInput("invalid packages")
            seen = set()
            for row in body["packages"]:
                exact(row, {"package", "version"})
                if not valid_package(row["package"]) or row["package"] in seen: raise BadInput("duplicate package")
                version(row["version"]); seen.add(row["package"])
            return
        if special == "changes":
            if set(body) - {"day", "criticality", "windows"} or "day" not in body or ("criticality" not in body and "windows" not in body): raise BadInput("invalid change")
            self.validate_day(body)
            if "criticality" in body and (not is_int(body["criticality"]) or not 1 <= body["criticality"] <= 5): raise BadInput("invalid criticality")
            if "windows" in body and (not isinstance(body["windows"], list) or not body["windows"] or len(set(body["windows"])) != len(body["windows"]) or not all(is_int(x) and 0 <= x <= 6 for x in body["windows"])): raise BadInput("invalid windows")
            return
        if path == "/tokens":
            if set(body) - {"role", "team_id", "token", "day"} or "token" not in body or "day" not in body: raise BadInput("invalid token body")
            if "role" in body:
                if body["role"] not in ("feed", "scanner") or "team_id" in body: raise BadInput("invalid role")
            elif "team_id" in body:
                if not valid_id(body["team_id"]): raise BadInput("invalid team")
            else: raise BadInput("target required")
            if not valid_nonempty(body["token"]): raise BadInput("token required")
            self.validate_day(body); return
        if path == "/plans":
            exact(body, {"day", "slots"}); self.validate_day(body)
            if not is_int(body["slots"]) or not 0 <= body["slots"] <= 1000: raise BadInput("invalid slots")
            return
        raise BadInput("unknown endpoint")


class Handler(BaseHTTPRequestHandler):
    server_version = "Exposure/1"
    protocol_version = "HTTP/1.1"

    @property
    def app(self) -> Exposure:
        return self.server.app  # type: ignore[attr-defined]

    def log_message(self, *_args):
        return

    def send(self, status: int, payload=None):
        data = b"" if payload is None else json.dumps(payload, separators=(",", ":")).encode()
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        if data:
            self.wfile.write(data)

    def fail(self, e: Exception):
        self.send(*err("validation_failed", str(e) or "validation failed"))

    def do_GET(self):  # noqa: C901
        with self.app.lock:
            parts = urlsplit(self.path)
            path = parts.path
            try:
                if path == "/health":
                    return self.send(200, {"status": "ok"})
                if path == "/_test/export":
                    return self.send(200, self.app.export())
                if path == "/summary":
                    caller, failure = self.app.auth(self.headers, {"ops"})
                    if failure: return self.send(*failure)
                    now = self.app.state["highest_day"]
                    rows = self.app.exposure_rows()
                    risk = overdue = exploited = 0
                    for row in rows:
                        adv = self.app.state["advisories"][row["advisory_id"]]
                        dep = self.app.state["deployments"][row["deployment_id"]]
                        criticality, _ = self.app.attr_at(dep, now)
                        risk += criticality * adv["severity"] * (10 if adv["exploited_day"] is not None and adv["exploited_day"] <= now else 1) * (5 if now > row["fix_by"] else 1)
                        overdue += int(row["overdue"])
                        exploited += int(row["exploited"])
                    return self.send(200, {"day": now, "open_exposures": len(rows), "overdue": overdue, "exploited_open": exploited, "risk": risk})
                if path == "/exposures":
                    caller, failure = self.app.auth(self.headers, {"ops", "team"})
                    if failure: return self.send(*failure)
                    q = parse_qs(parts.query, keep_blank_values=True)
                    if any(len(v) != 1 for v in q.values()) or set(q) - {"deployment_id", "limit", "after"}:
                        raise BadInput("invalid query")
                    dep_filter = q.get("deployment_id", [None])[0]
                    if dep_filter is not None:
                        if not valid_id(dep_filter) or dep_filter not in self.app.state["deployments"]:
                            return self.send(*err("not_found", "deployment not found"))
                        if caller.startswith("team:") and self.app.state["deployments"][dep_filter]["team_id"] != caller[5:]:
                            return self.send(*err("not_found", "deployment not found"))
                    limit = int(q.get("limit", ["100"])[0]) if q.get("limit", ["100"])[0].isdigit() else -1
                    if not 1 <= limit <= 500: raise BadInput("invalid limit")
                    after = q.get("after", [None])[0]
                    if after is not None:
                        bits = after.split("/")
                        if len(bits) != 2 or not valid_id(bits[0]) or not valid_id(bits[1]): raise BadInput("invalid after")
                    rows = self.app.exposure_rows(dep_filter)
                    if caller.startswith("team:"):
                        rows = [x for x in rows if self.app.state["deployments"][x["deployment_id"]]["team_id"] == caller[5:]]
                    if after is not None:
                        rows = [x for x in rows if (x["deployment_id"], x["advisory_id"]) > tuple(after.split("/"))]
                    return self.send(200, {"exposures": rows[:limit], "has_more": len(rows) > limit})
                if path.startswith("/deployments/") and path.count("/") == 2:
                    did = self.app.path_id(path.split("/")[2])
                    caller, failure = self.app.auth(self.headers, {"ops", "team"})
                    if failure: return self.send(*failure)
                    dep = self.app.state["deployments"].get(did)
                    if dep is None or (caller.startswith("team:") and dep["team_id"] != caller[5:]):
                        return self.send(*err("not_found", "deployment not found"))
                    return self.send(200, {"deployment": self.app.deployment_json(dep)})
                if path.startswith("/advisories/") and path.count("/") == 2:
                    aid = self.app.path_id(path.split("/")[2])
                    caller, failure = self.app.auth(self.headers, {"ops"})
                    if failure: return self.send(*failure)
                    adv = self.app.state["advisories"].get(aid)
                    if adv is None: return self.send(*err("not_found", "advisory not found"))
                    return self.send(200, {"advisory": adv})
                return self.send(*err("not_found", "unknown endpoint"))
            except BadInput as e:
                return self.fail(e)
            except (ValueError, TypeError):
                return self.fail(BadInput("invalid request"))

    def do_POST(self):  # noqa: C901, PLR0912, PLR0915
        with self.app.lock:
            parts = urlsplit(self.path)
            path = parts.path
            try:
                if path == "/_test/reset":
                    body = self.app.body(self)
                    self.app.reset(body)
                    return self.send(204)
                if path == "/_test/import":
                    body = self.app.body(self)
                    self.app.import_state(body)
                    return self.send(204)
                routes = {
                    "/releases": {"feed"}, "/advisories": {"feed"}, "/plans": {"ops"},
                    "/tokens": {"ops"},
                }
                special = None
                if path.startswith("/advisories/") and path.endswith("/exploited") and path.count("/") == 3:
                    special = "exploited"
                elif path.startswith("/deployments/") and path.endswith("/scans") and path.count("/") == 3:
                    special = "scans"
                elif path.startswith("/deployments/") and path.endswith("/changes") and path.count("/") == 3:
                    special = "changes"
                allowed = routes.get(path) or ({"feed"} if special == "exploited" else {"scanner"} if special == "scans" else {"ops"} if special == "changes" else None)
                if allowed is None:
                    return self.send(*err("not_found", "unknown endpoint"))
                caller, failure = self.app.auth(self.headers, allowed)
                if failure: return self.send(*failure)
                path_id = None
                if special:
                    path_id = self.app.path_id(path.split("/")[2])
                    if special == "scans" or special == "changes":
                        if path_id not in self.app.state["deployments"]: return self.send(*err("not_found", "deployment not found"))
                    elif path_id not in self.app.state["advisories"]: return self.send(*err("not_found", "advisory not found"))
                body = self.app.body(self)
                self.app.validate_route_body(path, special, body)
                key = self.app.key(self.headers)
                prior = self.app.idem_start(caller, key, "POST", path, body)
                if prior is not None:
                    return self.send(*prior[:2])

                if path == "/releases":
                    exact(body, {"package", "version", "day"})
                    if not valid_package(body["package"]): raise BadInput("invalid package")
                    version(body["version"]); day = self.app.validate_day(body)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")[0:2]))
                    pkg = self.app.state["releases"].setdefault(body["package"], {})
                    if body["version"] in pkg: answer = err("already_released")
                    else:
                        pkg[body["version"]] = day
                        answer = (201, {"release": {"package": body["package"], "version": body["version"], "day": day}})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 201 else None))

                if path == "/advisories":
                    exact(body, {"advisory_id", "package", "ranges", "severity", "likelihood", "day"})
                    aid = self.app.path_id(body["advisory_id"])
                    if not valid_package(body["package"]): raise BadInput("invalid package")
                    rs = self.app.ranges(body["ranges"])
                    if not is_int(body["severity"]) or not 0 <= body["severity"] <= 100 or not is_int(body["likelihood"]) or not 0 <= body["likelihood"] <= 1000: raise BadInput("invalid severity")
                    day = self.app.validate_day(body)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    if aid in self.app.state["advisories"]: answer = err("already_exists")
                    else:
                        adv = {"advisory_id": aid, "package": body["package"], "ranges": rs, "severity": body["severity"], "likelihood": body["likelihood"], "published_day": day, "exploited_day": None}
                        self.app.state["advisories"][aid] = adv
                        self.app.reconcile(day)
                        answer = (201, {"advisory": adv})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 201 else None))

                if special == "exploited":
                    exact(body, {"day"}); day = self.app.validate_day(body)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    adv = self.app.state["advisories"][path_id]
                    if adv["exploited_day"] is not None: answer = err("already_exploited")
                    else:
                        adv["exploited_day"] = day; answer = (200, {"advisory": adv})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 200 else None))

                if special == "scans":
                    exact(body, {"day", "packages"}); day = self.app.validate_day(body)
                    if not isinstance(body["packages"], list): raise BadInput("invalid packages")
                    packages = {}
                    for row in body["packages"]:
                        exact(row, {"package", "version"})
                        if not valid_package(row["package"]) or row["package"] in packages: raise BadInput("duplicate package")
                        version(row["version"]); packages[row["package"]] = row["version"]
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    for pkg, ver in packages.items():
                        if ver not in self.app.state["releases"].get(pkg, {}):
                            answer = err("unknown_release"); return self.send(*self.app.idem_finish(caller, key, "POST", path, body, answer))
                    dep = self.app.state["deployments"][path_id]
                    dep["packages"] = packages; dep["last_scan_day"] = day
                    dep["scans"].append({"day": day, "packages": packages})
                    self.app.reconcile(day, path_id)
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, 200, {"deployment": self.app.deployment_json(dep)}, day=day))

                if special == "changes":
                    if set(body) - {"day", "criticality", "windows"} or "day" not in body or ("criticality" not in body and "windows" not in body): raise BadInput("invalid change")
                    day = self.app.validate_day(body)
                    if "criticality" in body and (not is_int(body["criticality"]) or not 1 <= body["criticality"] <= 5): raise BadInput("invalid criticality")
                    if "windows" in body and (not isinstance(body["windows"], list) or not body["windows"] or len(set(body["windows"])) != len(body["windows"]) or not all(is_int(x) and 0 <= x <= 6 for x in body["windows"])): raise BadInput("invalid windows")
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    dep = self.app.state["deployments"][path_id]
                    crit = body.get("criticality", dep["criticality"]); wins = body.get("windows", dep["windows"])
                    dep["criticality"], dep["windows"] = crit, list(wins)
                    dep["changes"].append({"day": day, "criticality": crit, "windows": list(wins)})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, 200, {"deployment": self.app.deployment_json(dep)}, day=day))

                if path == "/tokens":
                    if set(body) - {"role", "team_id", "token", "day"} or "token" not in body or "day" not in body: raise BadInput("invalid token body")
                    target = None
                    if "role" in body:
                        if body["role"] not in ("feed", "scanner") or "team_id" in body: raise BadInput("invalid role")
                        target = body["role"]
                    elif "team_id" in body:
                        if not valid_id(body["team_id"]): raise BadInput("invalid team")
                        target = "team:" + body["team_id"]
                    else: raise BadInput("target required")
                    if not valid_nonempty(body["token"]): raise BadInput("token required")
                    day = self.app.validate_day(body)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    if target.startswith("team:") and target[5:] not in self.app.state["teams"]: return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("not_found", "team not found")))
                    if body["token"] in self.app.state["used_tokens"]: return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("token_taken")))
                    old = next((t for t, v in self.app.state["tokens"].items() if v["caller"] == target), None)
                    if old is None: return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("not_found", "caller not found")))
                    del self.app.state["tokens"][old]; self.app.state["tokens"][body["token"]] = {"caller": target, "kind": target.split(":", 1)[0], **({"team_id": target[5:]} if target.startswith("team:") else {})}; self.app.state["used_tokens"].append(body["token"])
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, 200, {"token": ({"team_id": target[5:], "day": day} if target.startswith("team:") else {"role": target, "day": day})}, day=day))

                if path == "/plans":
                    exact(body, {"day", "slots"}); day = self.app.validate_day(body)
                    if not is_int(body["slots"]) or not 0 <= body["slots"] <= 1000: raise BadInput("invalid slots")
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    if str(day) in self.app.state["plans"]: answer = err("already_planned")
                    else:
                        exposures = self.app.exposure_rows()
                        ranked = []
                        for row in exposures:
                            dep = self.app.state["deployments"][row["deployment_id"]]
                            crit, wins = self.app.attr_at(dep, day)
                            if day % 7 not in wins: continue
                            adv = self.app.state["advisories"][row["advisory_id"]]
                            current = dep["packages"].get(row["package"])
                            if current is None: continue
                            targets = [v for v in self.app.state["releases"].get(row["package"], {}) if version(v) > version(current) and not inside(v, adv["ranges"])]
                            if not targets: continue
                            weight = crit * adv["severity"] * (10 if adv["exploited_day"] is not None and adv["exploited_day"] <= day else 1) * (5 if day > row["fix_by"] else 1)
                            ranked.append(( -weight, row["deployment_id"], row["advisory_id"], row["package"], min(targets, key=version)))
                        ranked.sort()
                        upgrades = []; used = set()
                        for _, did, _, pkg, target in ranked:
                            if len(upgrades) >= body["slots"] or (did, pkg) in used: continue
                            upgrades.append({"deployment_id": did, "package": pkg, "version": target}); used.add((did, pkg))
                        plan = {"day": day, "slots": body["slots"], "upgrades": upgrades}
                        self.app.state["plans"][str(day)] = plan
                        answer = (201, {"plan": plan})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 201 else None))
                return self.send(*err("not_found", "unknown endpoint"))
            except BadInput as e:
                return self.fail(e)
            except (ValueError, TypeError):
                return self.fail(BadInput("invalid request"))


def main():
    port = int(os.environ.get("PORT", "8000"))
    path = os.environ.get("STATE_PATH", "/data/state.json")
    app = Exposure(path)
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.app = app  # type: ignore[attr-defined]
    server.daemon_threads = True
    server.serve_forever()


if __name__ == "__main__":
    main()
