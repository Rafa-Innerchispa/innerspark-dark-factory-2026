#!/usr/bin/env python3
"""Dependency-free HTTP implementation of Exposure Stage 4."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import secrets
import threading
import functools
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
PACKAGE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
VERSION_RE = re.compile(r"^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$")
TOKEN_RE = re.compile(r"^Bearer ([^ ]+)$")
ECOSYSTEMS = ("plain", "wren", "heron", "crane")
NUM = r"(?:0|[1-9][0-9]{0,8})"
WREN_RE = re.compile(rf"^({NUM})\.({NUM})\.({NUM})(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$")
HERON_RE = re.compile(rf"^(?:({NUM})!)?({NUM}(?:\.{NUM}){{0,4}})(?:(a|b|rc)({NUM})|\.(post|dev)({NUM}))?$")
CRANE_RE = re.compile(rf"^(?:({NUM}):)?([0-9][0-9A-Za-z.+~]*)(?:-([0-9A-Za-z.+~]+))?$")
HERON_RANK = {"dev": 0, "a": 1, "b": 2, "rc": 3, None: 4, "post": 5}


def pkg_key(ecosystem: str, package: str) -> str:
    return ecosystem + "\x00" + package


def _wren_key(text):
    m = WREN_RE.fullmatch(text)
    if not m: raise BadInput("invalid wren version")
    core = tuple(int(x) for x in m.groups()[:3])
    pre = m.group(4)
    ids = []
    if pre:
        for part in pre.split("."):
            if part.isdigit():
                if len(part) > 9 or (len(part) > 1 and part[0] == "0"): raise BadInput("invalid wren version")
                ids.append((1, int(part)))
            else: ids.append((0, part))
    return core, 1 if pre is None else 0, tuple(ids)


def _heron_key(text):
    m = HERON_RE.fullmatch(text)
    if not m: raise BadInput("invalid heron version")
    epoch, release, pre, pre_n, other, other_n = m.groups()
    nums = [int(x) for x in release.split(".")]
    while nums and nums[-1] == 0: nums.pop()
    kind, n = (pre, pre_n) if pre else (other, other_n)
    return int(epoch or 0), tuple(nums), HERON_RANK[kind], int(n or 0)


def _crane_weight(c):
    return {"~": -1, ".": 300, "+": 301}.get(c, ord(c))


def _crane_part(text):
    runs = []
    for letters, digits in re.findall(r"([^0-9]*)([0-9]*)", text):
        if letters or digits:
            runs.append((tuple(_crane_weight(c) for c in letters), int(digits or 0)))
    return tuple(runs) + (((0,), 0),)


def _crane_key(text):
    m = CRANE_RE.fullmatch(text)
    if not m or re.search(r"[0-9]{10}", text): raise BadInput("invalid crane version")
    epoch, upstream, revision = m.groups()
    return int(epoch or 0), _crane_part(upstream), _crane_part(revision or "0")


@functools.lru_cache(maxsize=None)
def version(ecosystem_or_text: str, text: str | None = None):
    ecosystem = ecosystem_or_text if text is not None else "plain"
    value = text if text is not None else ecosystem_or_text
    if ecosystem not in ECOSYSTEMS or not isinstance(value, str) or not value.isascii() or len(value) > 64:
        raise BadInput("invalid version")
    if ecosystem == "plain":
        if not VERSION_RE.fullmatch(value): raise BadInput("invalid version")
        return tuple(int(x) for x in value.split("."))
    if ecosystem == "wren": return _wren_key(value)
    if ecosystem == "heron": return _heron_key(value)
    return _crane_key(value)


def inside(*args) -> bool:
    if len(args) == 2:
        ecosystem, value, ranges = "plain", args[0], args[1]
    else:
        ecosystem, value, ranges = args
    at = version(ecosystem, value)
    for row in ranges:
        lo = version(ecosystem, row["introduced"]) if row["introduced"] is not None else None
        hi = version(ecosystem, row["fixed"]) if row["fixed"] is not None else None
        if (lo is None or at >= lo) and (hi is None or at < hi): return True
    return False


class BadInput(Exception):
    pass


def err(code: str, message: str = "request rejected") -> tuple[int, dict]:
    return code_status(code), {"error": {"code": code, "message": message}}


def code_status(code: str) -> int:
    return {"unauthenticated": 401, "forbidden": 403, "not_found": 404,
            "already_released": 409, "already_exists": 409,
            "already_exploited": 409, "already_planned": 409,
            "token_taken": 409, "idempotency_key_reuse": 409,
            "stale_time": 409, "unknown_release": 409, "withdrawn": 409,
            "before_publication": 409, "not_exposed": 409,
            "validation_failed": 422}.get(code, 400)


def is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def json_copy(v):
    return json.loads(json.dumps(v, separators=(",", ":"), sort_keys=True))


def valid_id(v: str) -> bool:
    return isinstance(v, str) and bool(ID_RE.fullmatch(v))


def valid_package(v: str) -> bool:
    return isinstance(v, str) and bool(PACKAGE_RE.fullmatch(v))


def valid_nonempty(v) -> bool:
    return isinstance(v, str) and bool(v)


def fix_by(opened: int, severity: int) -> int:
    return opened + (7 if severity >= 90 else 30 if severity >= 70 else 90 if severity >= 40 else 180)


def exact(obj: dict, fields: set[str]) -> None:
    if not isinstance(obj, dict) or set(obj) != fields:
        raise BadInput("unexpected fields")


def range_obj(r, ecosystem="plain") -> dict:
    exact(r, {"introduced", "fixed"})
    if r["introduced"] is not None:
        version(ecosystem, r["introduced"])
    if r["fixed"] is not None:
        version(ecosystem, r["fixed"])
    if r["introduced"] is not None and r["fixed"] is not None and version(ecosystem, r["introduced"]) >= version(ecosystem, r["fixed"]):
        raise BadInput("invalid range")
    return {"introduced": r["introduced"], "fixed": r["fixed"]}


def parse_requires(items, ecosystem, own_package):
    if not isinstance(items, list) or len(items) > 10:
        raise BadInput("invalid requires: must be list of ≤10 items")
    result = []
    seen = set()
    for item in items:
        exact(item, {"package", "range"})
        if not valid_package(item["package"]) or item["package"] == own_package:
            raise BadInput("invalid requires package")
        if item["package"] in seen:
            raise BadInput("invalid requires: duplicate package")
        seen.add(item["package"])
        range_obj(item["range"], ecosystem)
        result.append({"package": item["package"], "range": item["range"]})
    return result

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
            "scans": [], "freezes": [],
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
        "plans": {}, "acceptances": [], "history_log": [], "sequence": 0,
        "highest_day": 0, "idempotency": {}, "stage": 4, "as_of_floor": 0,
        "scan_floor": 0, "known_floor": 0,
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
            state.setdefault("as_of_floor", 0)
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

    def ecosystem(self, obj: dict) -> str:
        eco = obj.get("ecosystem", "plain")
        if eco not in ECOSYSTEMS:
            raise BadInput("invalid ecosystem")
        return eco

    def release_for(self, ecosystem, package, text, *, require=False):
        bucket = self.state["releases"].get(pkg_key(ecosystem, package), {})
        key = json.dumps(version(ecosystem, text), separators=(",", ":"))
        row = bucket.get(key)
        if row is None and require:
            raise KeyError(key)
        return row

    def release_items(self, ecosystem, package):
        return list(self.state["releases"].get(pkg_key(ecosystem, package), {}).values())

    def release_texts(self, ecosystem, package, *, usable=False):
        rows = self.release_items(ecosystem, package)
        if usable: rows = [r for r in rows if not r.get("yanked", False)]
        return sorted(rows, key=lambda r: version(ecosystem, r["version"]))

    def release_requires(self, ecosystem, package, version_text):
        row = self.release_for(ecosystem, package, version_text)
        return list(row.get("requires", [])) if row is not None else []

    def via_map(self, packages):
        edges = {}
        for source, running_version in packages.items():
            ecosystem, package = source.split("\x00", 1)
            edges[source] = []
            for requirement in self.release_requires(ecosystem, package, running_version):
                target = pkg_key(ecosystem, requirement["package"])
                if target in packages:
                    edges[source].append(target)
        required = {target for targets in edges.values() for target in targets}
        via = {source: set() for source in packages}
        for top in sorted(set(packages) - required):
            name = top.split("\x00", 1)[1]
            seen, stack = set(), [top]
            while stack:
                source = stack.pop()
                if source in seen:
                    continue
                seen.add(source)
                via[source].add(name)
                stack.extend(edges.get(source, []))
        return {source: sorted(names) for source, names in via.items()}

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

    def mutation_seq(self) -> int:
        return int(self.state.get("sequence", 0)) + 1

    def cutoff_for_known(self, known):
        if known is None:
            return None
        for event in self.state.get("history_log", []):
            if event.get("accept_day", event.get("day", 0)) > known:
                return event.get("seq", 0)
        return None

    def record_seq_allowed(self, record, cutoff):
        return cutoff is None or record.get("seq", 0) < cutoff

    def validate_day(self, body: dict) -> int:
        if "day" not in body or not is_int(body["day"]) or body["day"] < 0:
            raise BadInput("invalid day")
        return body["day"]

    def ranges(self, rs, ecosystem="plain") -> list[dict]:
        if not isinstance(rs, list) or not 1 <= len(rs) <= 10:
            raise BadInput("invalid ranges")
        return [range_obj(r, ecosystem) for r in rs]

    def attr_at(self, dep: dict, day: int) -> tuple[int, list[int]]:
        selected = dep["changes"][0]
        for row in dep["changes"]:
            if row["day"] <= day and (row["day"], row.get("seq", 0)) >= (selected["day"], selected.get("seq", 0)):
                selected = row
        return selected["criticality"], selected["windows"]

    def packages_at(self, dep: dict, day: int) -> dict:
        selected = {}
        for scan in sorted(dep.get("scans", []), key=lambda x: (x["day"], x.get("seq", 0))):
            if scan["day"] <= day:
                selected = scan["packages"]
        return selected

    def last_scan_at(self, dep: dict, day: int):
        days = [scan["day"] for scan in dep.get("scans", []) if scan["day"] <= day]
        return max(days) if days else None

    def current_packages(self, dep: dict, cutoff=None):
        scan = self.scan_at(dep, self.state["highest_day"], cutoff)
        return dict(scan.get("packages", {})) if scan else dict(dep.get("packages", {}))

    def parse_as_of(self, raw):
        if raw is None:
            return None
        if not isinstance(raw, str) or not re.fullmatch(r"[0-9]+", raw):
            raise BadInput("invalid as_of")
        value = int(raw)
        if value > self.state["highest_day"] or value < self.state.get("as_of_floor", 0):
            raise BadInput("invalid as_of")
        return value

    def advisory_at(self, adv: dict, day: int, cutoff=None):
        history = [h for h in adv.get("history", [])
                   if h.get("day", adv.get("published_day", 0)) <= day and self.record_seq_allowed(h, cutoff)]
        if not history:
            return None
        current = max(history, key=lambda h: (h["day"], h.get("seq", 0)))
        withdrawn = adv.get("withdrawn_day")
        if withdrawn is not None and withdrawn <= day and self.record_seq_allowed(
                {"seq": adv.get("withdrawn_seq", 0)}, cutoff):
            return None
        return current

    def public_advisory(self, adv: dict) -> dict:
        fields = ("advisory_id", "ecosystem", "package", "ranges", "severity",
                  "likelihood", "published_day", "exploited_day", "amended_day",
                  "withdrawn_day")
        return {name: json_copy(adv[name]) for name in fields if name in adv}

    def scan_at(self, dep: dict, day: int, cutoff=None):
        scans = [s for s in dep.get("scans", [])
                 if s.get("day", 0) <= day and self.record_seq_allowed(s, cutoff)]
        return max(scans, key=lambda s: (s["day"], s.get("seq", 0))) if scans else None

    def accepted_until(self, did, aid, day, cutoff=None):
        values = [a["until"] for a in self.state.get("acceptances", [])
                  if a["deployment_id"] == did and a["advisory_id"] == aid
                  and a.get("from", a.get("day", 0)) <= day <= a["until"]
                  and self.record_seq_allowed(a, cutoff)]
        return max(values) if values else None

    def reconcile(self, day: int, only: str | None = None) -> None:
        deps = [only] if only is not None else list(self.state["deployments"])
        for did in deps:
            dep = self.state["deployments"].get(did)
            if dep is None:
                continue
            held = {}
            for aid, adv in self.state["advisories"].items():
                pkey = pkg_key(adv.get("ecosystem", "plain"), adv["package"])
                running = dep["packages"].get(pkey)
                if running is not None and inside(adv.get("ecosystem", "plain"), running, adv["ranges"]):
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
                    adv = self.state["advisories"][aid]
                    row = {"deployment_id": did, "advisory_id": aid, "ecosystem": adv.get("ecosystem", "plain"), "package": adv["package"],
                           "version": running, "opened_day": day}
                    self.state["open_exposures"][key] = row
                    self.state["exposure_events"].append({**row, "closed_day": None})

    def exposure_rows(self, deployment_filter=None, as_of=None, known=None):
        now = self.state["highest_day"] if as_of is None else as_of
        cutoff = self.cutoff_for_known(known)
        rows = []
        for did in sorted(self.state["deployments"]):
            if deployment_filter is not None and did != deployment_filter:
                continue
            dep = self.state["deployments"][did]
            for aid, adv in self.state["advisories"].items():
                eco = adv.get("ecosystem", "plain")
                pkey = pkg_key(eco, adv["package"])
                moments = []
                for scan in dep.get("scans", []):
                    if scan.get("day", 0) <= now and self.record_seq_allowed(scan, cutoff):
                        moments.append((scan["day"], scan.get("seq", 0), "scan", scan))
                for history in adv.get("history", []):
                    if history.get("day", adv.get("published_day", 0)) <= now and self.record_seq_allowed(history, cutoff):
                        moments.append((history.get("day", 0), history.get("seq", 0), "advisory", history))
                if adv.get("withdrawn_day") is not None and self.record_seq_allowed(
                        {"seq": adv.get("withdrawn_seq", 0)}, cutoff):
                    if adv["withdrawn_day"] <= now:
                        moments.append((adv["withdrawn_day"], adv.get("withdrawn_seq", 0), "withdrawal", None))
                moments.sort(key=lambda item: (item[0], item[1], item[2]))
                running = None
                state = None
                opened = None
                for moment_day, _seq, kind, value in moments:
                    if kind == "scan":
                        running = value.get("packages", {})
                    elif kind == "advisory":
                        state = value
                    else:
                        state = None
                    exposed = running is not None and state is not None and pkey in running and inside(eco, running[pkey], state["ranges"])
                    if exposed and opened is None:
                        opened = moment_day
                    elif not exposed and opened is not None:
                        opened = None
                if opened is None or running is None or state is None or pkey not in running or not inside(eco, running[pkey], state["ranges"]):
                    continue
                due = fix_by(opened, state["severity"])
                accepted = self.accepted_until(did, aid, now, cutoff)
                flag_day = adv.get("exploited_day")
                flag_allowed = flag_day is not None and self.record_seq_allowed(
                    {"seq": adv.get("exploited_seq", 0)}, cutoff) and flag_day <= now
                packages = running
                via = self.via_map(packages).get(pkey, [])
                rows.append({"deployment_id": did, "advisory_id": aid, "ecosystem": eco,
                             "package": adv["package"], "version": running[pkey], "via": via,
                             "opened_day": opened, "fix_by": due, "severity": state["severity"],
                             "exploited": flag_allowed and flag_day <= now,
                             "overdue": now > due and accepted is None,
                             "accepted_until": accepted})
        return sorted(rows, key=lambda x: (x["deployment_id"], x["advisory_id"]))

    def deployment_json(self, dep: dict, day=None) -> dict:
        if day is None:
            criticality, windows = dep["criticality"], dep["windows"]
            packages = self.current_packages(dep)
            last = max((scan["day"] for scan in dep.get("scans", [])), default=None)
        else:
            criticality, windows = self.attr_at(dep, day)
            packages, last = self.packages_at(dep, day), self.last_scan_at(dep, day)
        return {"deployment_id": dep["deployment_id"], "team_id": dep["team_id"],
                "criticality": criticality, "windows": list(windows),
                "packages": [{"ecosystem": p.split("\x00", 1)[0], "package": p.split("\x00", 1)[1], "version": v} for p, v in sorted(packages.items())],
                "last_scan_day": last}

    def upgrade_cost(self, upgrades):
        groups = set()
        cost = 0
        for upgrade in upgrades:
            eco = upgrade["ecosystem"]
            if eco == "plain":
                cost += 1
            else:
                canon = json.dumps(version(eco, upgrade["version"]), separators=(",", ":"))
                groups.add((eco, upgrade["package"], canon))
        return cost + len(groups)

    def requirements_of(self, key, version_text):
        eco, package = key.split("\x00", 1)
        row = self.release_for(eco, package, version_text)
        return list(row.get("requires", [])) if row is not None else []

    def broken_requirements(self, deployment_id, upgrades):
        dep = self.state["deployments"][deployment_id]
        running = dict(dep["packages"])
        moved = set()
        for upgrade in upgrades:
            if upgrade["deployment_id"] != deployment_id:
                continue
            key = pkg_key(upgrade["ecosystem"], upgrade["package"])
            running[key] = upgrade["version"]
            moved.add(key)
        for key in sorted(running):
            eco = key.split("\x00", 1)[0]
            for requirement in self.requirements_of(key, running[key]):
                required_key = pkg_key(eco, requirement["package"])
                if key not in moved and required_key not in moved:
                    continue
                there = running.get(required_key)
                if there is None or not inside(eco, there, [requirement["range"]]):
                    return key, running[key], required_key, requirement["range"], there
        return None

    def closing_set(self, upgrades, slots, done, deployment_id, targets, key):
        dep = self.state["deployments"][deployment_id]
        running = dep["packages"]

        def newer(package_key):
            current = running.get(package_key)
            if current is None or (deployment_id, package_key) in done:
                return []
            eco, name = package_key.split("\x00", 1)
            current_order = version(eco, current)
            return [row["version"] for row in self.release_texts(eco, name, usable=True)
                    if version(eco, row["version"]) > current_order]

        def make_extra(chosen):
            extra = []
            for package_key in sorted(chosen):
                eco, name = package_key.split("\x00", 1)
                extra.append({"deployment_id": deployment_id, "ecosystem": eco,
                              "package": name, "version": chosen[package_key]})
            return extra

        queue = [{key: target} for target in targets]
        position = 0
        seen = set()
        while position < len(queue):
            chosen = queue[position]
            position += 1
            signature = frozenset(chosen.items())
            if signature in seen:
                continue
            seen.add(signature)
            extra = make_extra(chosen)
            if self.upgrade_cost(upgrades + extra) > slots:
                continue
            problem = self.broken_requirements(deployment_id, upgrades + extra)
            if problem is None:
                return extra
            holder, _, required, wanted, _ = problem
            if required not in chosen:
                eco = required.split("\x00", 1)[0]
                for target in newer(required):
                    if inside(eco, target, [wanted]):
                        queue.append({**chosen, required: target})
            if holder not in chosen:
                for target in newer(holder):
                    queue.append({**chosen, holder: target})
        return None

    def build_plan(self, day, slots):
        exposures = self.exposure_rows()
        ranked = []
        for row in exposures:
            did = row["deployment_id"]
            dep = self.state["deployments"][did]
            crit, wins = self.attr_at(dep, day)
            if day % 7 not in wins:
                continue
            if any(freeze["from"] <= day <= freeze["until"] for freeze in dep.get("freezes", [])):
                continue
            if self.accepted_until(did, row["advisory_id"], day) is not None:
                continue
            adv = self.state["advisories"][row["advisory_id"]]
            eco, pname = row["ecosystem"], row["package"]
            key = pkg_key(eco, pname)
            current = self.current_packages(dep).get(key)
            if current is None:
                continue
            current_order = version(eco, current)
            targets = [rel["version"] for rel in self.release_texts(eco, pname, usable=True)
                       if version(eco, rel["version"]) > current_order
                       and not inside(eco, rel["version"], adv["ranges"])]
            if not targets:
                continue
            multiplier = 10 if adv["exploited_day"] is not None and adv["exploited_day"] <= day else 1
            if day > row["fix_by"]:
                multiplier *= 5
            weight = crit * adv["severity"] * multiplier
            ranked.append(((-weight, did, row["advisory_id"]), did, row["advisory_id"],
                           eco, pname, key, targets))
        ranked.sort(key=lambda item: item[0])
        upgrades = []
        done = set()
        while True:
            added = False
            for _, did, _, eco, pname, key, targets in ranked:
                if (did, key) in done:
                    continue
                for target in targets:
                    candidate = {"deployment_id": did, "ecosystem": eco,
                                 "package": pname, "version": target}
                    if self.upgrade_cost(upgrades + [candidate]) > slots:
                        continue
                    if self.broken_requirements(did, upgrades + [candidate]) is not None:
                        continue
                    upgrades.append(candidate)
                    done.add((did, key))
                    added = True
                    break
                if added:
                    break
            if added:
                continue
            chosen_extra = None
            for _, did, _, eco, pname, key, targets in ranked:
                if (did, key) in done:
                    continue
                extra = self.closing_set(upgrades, slots, done, did, targets, key)
                if extra:
                    chosen_extra = extra
                    break
            if chosen_extra is None:
                break
            upgrades.extend(chosen_extra)
            for upgrade in chosen_extra:
                done.add((upgrade["deployment_id"], pkg_key(upgrade["ecosystem"], upgrade["package"])))
        return {"day": day, "slots": slots, "upgrades": upgrades}

    def finish_mutation(self, caller, key, method, path, body, status, payload, day=None):
        if status in (200, 201) and day is not None:
            seq = self.mutation_seq()
            self.state["sequence"] = seq
            self.state.setdefault("history_log", []).append({
                "seq": seq, "day": day, "accept_day": max(self.state.get("highest_day", 0), day),
                "path": path, "body": json_copy(body)})
            self.accept_day(day)
        return self.idem_finish(caller, key, method, path, body, (status, payload))

    def reset(self, body):
        self.state = reset_state(body, self.producer)
        self.save()

    def import_state(self, doc):
        if not isinstance(doc, dict) or doc.get("format") not in ("exposure-stage1-v1", "exposure-stage2-v1", "exposure-stage3-v1", "exposure-stage4-v1"):
            raise BadInput("foreign export")
        state = doc.get("state")
        if not isinstance(state, dict) or not isinstance(doc.get("signature"), str):
            raise BadInput("invalid export")
        if doc["format"] == "exposure-stage4-v1":
            canonical = json.dumps(state, separators=(",", ":"), sort_keys=True)
            expected = hashlib.sha256((self.producer + canonical).encode()).hexdigest()
            if not secrets.compare_digest(doc["signature"], expected): raise BadInput("foreign export")
        elif not re.fullmatch(r"[0-9a-f]{64}", doc["signature"]):
            raise BadInput("foreign export")
        required = {"teams", "deployments", "tokens", "used_tokens", "releases", "advisories", "open_exposures", "exposure_events", "plans", "highest_day", "idempotency"}
        if not required.issubset(state):
            raise BadInput("invalid export")
        if not is_int(state["highest_day"]) or state["highest_day"] < 0:
            raise BadInput("invalid export")
        restored = json_copy(state)

        restored.setdefault("acceptances", [])
        restored.setdefault("history_log", [])
        restored.setdefault("sequence", 0)
        restored.setdefault("scan_floor", 0)
        restored.setdefault("known_floor", 0)

        for bucket in restored.get("releases", {}).values():
            for row in bucket.values():
                row.setdefault("requires", [])
        if doc["format"] in ("exposure-stage1-v1", "exposure-stage2-v1"):
            restored["as_of_floor"] = restored["highest_day"]
            restored["scan_floor"] = restored["highest_day"]
            restored["known_floor"] = restored["highest_day"]
        elif doc["format"] == "exposure-stage3-v1":
            restored["scan_floor"] = restored["highest_day"]
            restored["known_floor"] = restored["highest_day"]
        else:
            restored.setdefault("as_of_floor", 0)
        if doc["format"] == "exposure-stage1-v1":
            # Stage 1 exports use package names as keys. Migrate them to the
            # ecosystem-qualified representation while retaining completed
            # idempotency responses byte-for-byte.
            releases = {}
            for package, versions in restored.get("releases", {}).items():
                bucket = {}
                for text, day in versions.items():
                    canon = json.dumps(version("plain", text), separators=(",", ":"))
                    bucket[canon] = {"ecosystem": "plain", "package": package, "version": text, "day": day, "yanked": False}
                releases[pkg_key("plain", package)] = bucket
            restored["releases"] = releases
            for dep in restored.get("deployments", {}).values():
                dep["packages"] = {pkg_key("plain", p): v for p, v in dep.get("packages", {}).items()}
                dep.setdefault("freezes", [])
            for adv in restored.get("advisories", {}).values():
                adv.setdefault("ecosystem", "plain")
            for row in restored.get("open_exposures", {}).values():
                row.setdefault("ecosystem", "plain")
            for row in restored.get("exposure_events", []):
                row.setdefault("ecosystem", "plain")
            for plan in restored.get("plans", {}).values():
                for upgrade in plan.get("upgrades", []): upgrade.setdefault("ecosystem", "plain")
        restored["stage"] = 4
        restored["producer"] = self.producer
        for dep in restored.get("deployments", {}).values():
            for index, scan in enumerate(dep.get("scans", []), 1):
                scan.setdefault("seq", index)
            for index, change in enumerate(dep.get("changes", []), 1):
                change.setdefault("seq", index)
        for index, adv in enumerate(restored.get("advisories", {}).values(), 1):
            adv.setdefault("history", [{"day": adv.get("published_day", 0), "seq": index,
                                         "ranges": adv["ranges"], "severity": adv["severity"]}])
            adv.setdefault("published_seq", index)
            adv.setdefault("exploited_flag_day", adv.get("exploited_day"))
            adv.setdefault("exploited_seq", 0)
            adv.setdefault("amended_day", None)
            adv.setdefault("withdrawn_day", None)
        restored["sequence"] = max(restored.get("sequence", 0), len(restored.get("history_log", [])))
        self.state = restored
        self.save()

    def export(self):
        state = json_copy(self.state)
        state.pop("producer", None)
        canonical = json.dumps(state, separators=(",", ":"), sort_keys=True)
        return {"format": "exposure-stage4-v1", "signature": hashlib.sha256((self.producer + canonical).encode()).hexdigest(), "state": state}

    def validate_route_body(self, path, special, body):
        """Validate the complete request shape before idempotency lookup.

        The contract deliberately puts body validation before repeated-key handling;
        keeping this side-effect-free pass separate makes that ordering explicit.
        """
        if path == "/releases":
            if set(body) - {"ecosystem", "package", "version", "day", "requires"} or not {"package", "version", "day"}.issubset(body): raise BadInput("unexpected fields")
            eco = self.ecosystem(body)
            if not valid_package(body["package"]): raise BadInput("invalid package")
            requires = parse_requires(body.get("requires", []), eco, body["package"])
            version(eco, body["version"]); self.validate_day(body); return
        if path == "/advisories":
            if set(body) - {"ecosystem", "advisory_id", "package", "ranges", "severity", "likelihood", "day"} or not {"advisory_id", "package", "ranges", "severity", "likelihood", "day"}.issubset(body): raise BadInput("unexpected fields")
            eco = self.ecosystem(body)
            self.path_id(body["advisory_id"])
            if not valid_package(body["package"]): raise BadInput("invalid package")
            self.ranges(body["ranges"], eco)
            if not is_int(body["severity"]) or not 0 <= body["severity"] <= 100 or not is_int(body["likelihood"]) or not 0 <= body["likelihood"] <= 1000: raise BadInput("invalid severity")
            self.validate_day(body); return
        if special == "exploited":
            if set(body) - {"day", "since"} or "day" not in body: raise BadInput("invalid exploit")
            self.validate_day(body)
            if "since" in body and (not is_int(body["since"]) or body["since"] < 0 or body["since"] > body["day"]): raise BadInput("invalid since")
            return
        if special == "amendments":
            if set(body) - {"day", "ranges", "severity"} or "day" not in body or ("ranges" not in body and "severity" not in body): raise BadInput("invalid amendment")
            day = self.validate_day(body)
            if "ranges" in body:
                aid = path.split("/")[2] if path.count("/") >= 2 else ""
                eco = self.state["advisories"].get(aid, {}).get("ecosystem", "plain")
                self.ranges(body["ranges"], eco)
            if "severity" in body and (not is_int(body["severity"]) or not 0 <= body["severity"] <= 100): raise BadInput("invalid severity")
            return
        if special == "withdrawal":
            exact(body, {"day"}); self.validate_day(body); return
        if special == "scans":
            exact(body, {"day", "packages"}); self.validate_day(body)
            if not isinstance(body["packages"], list): raise BadInput("invalid packages")
            seen = set()
            for row in body["packages"]:
                if set(row) - {"ecosystem", "package", "version"} or not {"package", "version"}.issubset(row): raise BadInput("unexpected fields")
                eco = self.ecosystem(row)
                pkey = pkg_key(eco, row["package"])
                if not valid_package(row["package"]) or pkey in seen: raise BadInput("duplicate package")
                version(eco, row["version"]); seen.add(pkey)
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
        if path == "/yanks":
            if set(body) - {"ecosystem", "package", "version", "day"} or not {"package", "version", "day"}.issubset(body): raise BadInput("unexpected fields")
            eco = self.ecosystem(body)
            if not valid_package(body["package"]): raise BadInput("invalid package")
            version(eco, body["version"]); self.validate_day(body); return
        if path == "/freezes":
            exact(body, {"deployment_id", "from", "until", "day"})
            self.path_id(body["deployment_id"]); day = self.validate_day(body)
            if not is_int(body["from"]) or not is_int(body["until"]) or body["from"] < day or body["until"] < body["from"]: raise BadInput("invalid freeze")
            return
        if path == "/acceptances":
            exact(body, {"deployment_id", "advisory_id", "until", "day"})
            self.path_id(body["deployment_id"]); self.path_id(body["advisory_id"])
            day = self.validate_day(body)
            if not is_int(body["until"]) or body["until"] < day: raise BadInput("invalid acceptance")
            return
        raise BadInput("unknown endpoint")


class Handler(BaseHTTPRequestHandler):
    server_version = "Exposure/3"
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

    def dashboard(self):
        html = """<!doctype html><html><head><meta charset=utf-8><title>Exposure</title></head><body>
<label>Ops token <input data-testid="dashboard-token" type="text"></label><button data-testid="dashboard-open">Open</button><button data-testid="dashboard-refresh" hidden>Refresh</button>
<div data-testid="dashboard-error" hidden></div><main data-testid="fleet" hidden>
<section><span data-testid="summary-day"></span><span data-testid="summary-open-exposures"></span><span data-testid="summary-overdue"></span><span data-testid="summary-exploited-open"></span><span data-testid="summary-risk"></span></section>
<label>Ecosystem <select data-testid="exposures-ecosystem"><option value="">all</option><option value="plain">plain</option><option value="wren">wren</option><option value="heron">heron</option><option value="crane">crane</option></select></label><div data-testid="exposures"></div></main>
<script>
(()=>{const $=s=>document.querySelector('[data-testid="'+s+'"]'), token=$('dashboard-token'), open=$('dashboard-open'), refresh=$('dashboard-refresh'), error=$('dashboard-error'), fleet=$('fleet'), select=$('exposures-ecosystem'), names=['day','open-exposures','overdue','exploited-open','risk'];
function row(e){const id='exposure-'+e.deployment_id+'/'+e.advisory_id, d=document.createElement('div');d.dataset.testid=id; let p=document.createElement('span');p.dataset.testid=id+'-package';p.textContent=e.ecosystem+' '+e.package;d.append(p); let v=document.createElement('span');v.dataset.testid=id+'-version';v.textContent=e.version;d.append(v);let due=document.createElement('span');due.dataset.testid=id+'-due';due.textContent=e.fix_by;d.append(due);let st=document.createElement('span');st.dataset.testid=id+'-state';st.textContent=e.exploited?'exploited':e.overdue?'overdue':'open';d.append(st);return d}
async function load(){const t=token.value, h={'Authorization':'Bearer '+t}; const s=await fetch('/summary',{headers:h}); if(!s.ok){error.hidden=false;error.textContent='invalid operations token';fleet.hidden=true;refresh.hidden=true;return} error.hidden=true;fleet.hidden=false;refresh.hidden=false;const sum=await s.json(); for(const n of names) $('summary-'+n).textContent=sum[n.replaceAll('-','_')]; const q=select.value?('?ecosystem='+encodeURIComponent(select.value)):'';const x=await fetch('/exposures'+q,{headers:h});const body=await x.json();const box=$('exposures');box.replaceChildren(...body.exposures.slice(0,50).map(row));}
open.onclick=load;refresh.onclick=load;select.onchange=load;})();
</script></body></html>"""
        data = html.encode()
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(data))); self.send_header("Connection", "close"); self.end_headers(); self.wfile.write(data)

    def do_GET(self):  # noqa: C901
        with self.app.lock:
            parts = urlsplit(self.path)
            path = parts.path
            try:
                if path == "/health":
                    return self.send(200, {"status": "ok"})
                if path == "/dashboard":
                    return self.dashboard()
                if path == "/_test/export":
                    return self.send(200, self.app.export())
                if path == "/summary":
                    caller, failure = self.app.auth(self.headers, {"ops"})
                    if failure: return self.send(*failure)
                    q = parse_qs(parts.query, keep_blank_values=True)
                    if any(len(v) != 1 for v in q.values()) or set(q) - {"as_of", "known"}:
                        raise BadInput("invalid query")
                    as_of = self.app.parse_as_of(q.get("as_of", [None])[0])
                    known = q.get("known", [None])[0]
                    if known is not None:
                        if as_of is None or not re.fullmatch(r"[0-9]+", known) or int(known) < as_of or int(known) < self.app.state.get("known_floor", 0) or int(known) > self.app.state["highest_day"]:
                            raise BadInput("invalid known")
                        known = int(known)
                    now = self.app.state["highest_day"] if as_of is None else as_of
                    rows = self.app.exposure_rows(as_of=as_of, known=known)
                    risk = overdue = exploited = 0
                    for row in rows:
                        adv = self.app.state["advisories"][row["advisory_id"]]
                        dep = self.app.state["deployments"][row["deployment_id"]]
                        criticality, _ = self.app.attr_at(dep, now)
                        if row.get("accepted_until") is None:
                            risk += criticality * row.get("severity", adv["severity"]) * (10 if row["exploited"] else 1) * (5 if now > row["fix_by"] else 1)
                        overdue += int(row["overdue"])
                        exploited += int(row["exploited"])
                    return self.send(200, {"day": now, "open_exposures": len(rows), "overdue": overdue, "exploited_open": exploited, "risk": risk})
                if path == "/exposures":
                    caller, failure = self.app.auth(self.headers, {"ops", "team"})
                    if failure: return self.send(*failure)
                    q = parse_qs(parts.query, keep_blank_values=True)
                    if any(len(v) != 1 for v in q.values()) or set(q) - {"deployment_id", "limit", "after", "ecosystem", "as_of", "known"}:
                        raise BadInput("invalid query")
                    eco_filter = q.get("ecosystem", [None])[0]
                    if eco_filter is not None and eco_filter not in ECOSYSTEMS: raise BadInput("invalid ecosystem")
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
                    as_of = self.app.parse_as_of(q.get("as_of", [None])[0])
                    known = q.get("known", [None])[0]
                    if known is not None:
                        if as_of is None or not re.fullmatch(r"[0-9]+", known) or int(known) < as_of or int(known) < self.app.state.get("known_floor", 0) or int(known) > self.app.state["highest_day"]:
                            raise BadInput("invalid known")
                        known = int(known)
                    rows = self.app.exposure_rows(dep_filter, as_of=as_of, known=known)
                    if eco_filter is not None: rows = [x for x in rows if x["ecosystem"] == eco_filter]
                    if caller.startswith("team:"):
                        rows = [x for x in rows if self.app.state["deployments"][x["deployment_id"]]["team_id"] == caller[5:]]
                    if after is not None:
                        rows = [x for x in rows if (x["deployment_id"], x["advisory_id"]) > tuple(after.split("/"))]
                    return self.send(200, {"exposures": rows[:limit], "has_more": len(rows) > limit})
                if path.startswith("/deployments/") and path.count("/") == 2:
                    caller, failure = self.app.auth(self.headers, {"ops", "team"})
                    if failure: return self.send(*failure)
                    did = self.app.path_id(path.split("/")[2])
                    dep = self.app.state["deployments"].get(did)
                    if dep is None or (caller.startswith("team:") and dep["team_id"] != caller[5:]):
                        return self.send(*err("not_found", "deployment not found"))
                    q = parse_qs(parts.query, keep_blank_values=True)
                    if any(len(v) != 1 for v in q.values()) or set(q) - {"as_of"}:
                        raise BadInput("invalid query")
                    as_of = self.app.parse_as_of(q.get("as_of", [None])[0])
                    return self.send(200, {"deployment": self.app.deployment_json(dep, as_of)})
                if path.startswith("/advisories/") and path.count("/") == 2:
                    caller, failure = self.app.auth(self.headers, {"ops"})
                    if failure: return self.send(*failure)
                    aid = self.app.path_id(path.split("/")[2])
                    adv = self.app.state["advisories"].get(aid)
                    if adv is None: return self.send(*err("not_found", "advisory not found"))
                    return self.send(200, {"advisory": self.app.public_advisory(adv)})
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
                    "/tokens": {"ops"}, "/yanks": {"feed"}, "/freezes": {"team", "ops"},
                    "/acceptances": {"team", "ops"},
                }
                special = None
                if path.startswith("/advisories/") and path.endswith("/exploited") and path.count("/") == 3:
                    special = "exploited"
                elif path.startswith("/advisories/") and path.endswith("/amendments") and path.count("/") == 3:
                    special = "amendments"
                elif path.startswith("/advisories/") and path.endswith("/withdrawal") and path.count("/") == 3:
                    special = "withdrawal"
                elif path.startswith("/deployments/") and path.endswith("/scans") and path.count("/") == 3:
                    special = "scans"
                elif path.startswith("/deployments/") and path.endswith("/changes") and path.count("/") == 3:
                    special = "changes"
                allowed = routes.get(path) or ({"feed"} if special in ("exploited", "amendments", "withdrawal") else {"scanner"} if special == "scans" else {"ops"} if special == "changes" else None)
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
                    if set(body) - {"ecosystem", "package", "version", "day", "requires"} or not {"package", "version", "day"}.issubset(body): raise BadInput("unexpected fields")
                    eco = self.app.ecosystem(body)
                    if not valid_package(body["package"]): raise BadInput("invalid package")
                    requires = parse_requires(body.get("requires", []), eco, body["package"])
                    version(eco, body["version"]); day = self.app.validate_day(body)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")[0:2]))
                    pkg = self.app.state["releases"].setdefault(pkg_key(eco, body["package"]), {})
                    rkey = json.dumps(version(eco, body["version"]), separators=(",", ":"))
                    if rkey in pkg: answer = err("already_released")
                    else:
                        pkg[rkey] = {"ecosystem": eco, "package": body["package"], "version": body["version"], "day": day, "requires": requires, "yanked": False}
                        answer = (201, {"release": {"ecosystem": eco, "package": body["package"], "version": body["version"], "day": day, "requires": requires}})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 201 else None))

                if path == "/advisories":
                    if set(body) - {"ecosystem", "advisory_id", "package", "ranges", "severity", "likelihood", "day"} or not {"advisory_id", "package", "ranges", "severity", "likelihood", "day"}.issubset(body): raise BadInput("unexpected fields")
                    eco = self.app.ecosystem(body)
                    aid = self.app.path_id(body["advisory_id"])
                    if not valid_package(body["package"]): raise BadInput("invalid package")
                    rs = self.app.ranges(body["ranges"], eco)
                    if not is_int(body["severity"]) or not 0 <= body["severity"] <= 100 or not is_int(body["likelihood"]) or not 0 <= body["likelihood"] <= 1000: raise BadInput("invalid severity")
                    day = self.app.validate_day(body)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    if aid in self.app.state["advisories"]: answer = err("already_exists")
                    else:
                        seq = self.app.mutation_seq()
                        adv = {"advisory_id": aid, "ecosystem": eco, "package": body["package"], "ranges": rs, "severity": body["severity"], "likelihood": body["likelihood"], "published_day": day, "published_seq": seq, "exploited_day": None, "exploited_flag_day": None, "exploited_seq": 0, "amended_day": None, "withdrawn_day": None, "withdrawn_seq": 0,
                               "history": [{"day": day, "seq": seq, "ranges": rs, "severity": body["severity"]}]}
                        self.app.state["advisories"][aid] = adv
                        self.app.reconcile(day)
                        answer = (201, {"advisory": self.app.public_advisory(adv)})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 201 else None))

                if special == "amendments":
                    adv = self.app.state["advisories"][path_id]
                    day = None
                    if adv.get("withdrawn_day") is not None: answer = err("withdrawn")
                    else:
                        day = self.app.validate_day(body)
                        if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                        seq = self.app.mutation_seq()
                        if "ranges" in body:
                            adv["ranges"] = self.app.ranges(body["ranges"], adv.get("ecosystem", "plain"))
                        if "severity" in body: adv["severity"] = body["severity"]
                        adv["amended_day"] = day
                        adv.setdefault("history", []).append({"day": day, "seq": seq, "ranges": adv["ranges"], "severity": adv["severity"]})
                        self.app.reconcile(day)
                        answer = (200, {"advisory": self.app.public_advisory(adv)})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 200 else None))

                if special == "withdrawal":
                    adv = self.app.state["advisories"][path_id]
                    day = None
                    if adv.get("withdrawn_day") is not None: answer = err("withdrawn")
                    else:
                        day = self.app.validate_day(body)
                        if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                        adv["withdrawn_day"] = day; adv["withdrawn_seq"] = self.app.mutation_seq()
                        self.app.reconcile(day)
                        answer = (200, {"advisory": self.app.public_advisory(adv)})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 200 else None))

                if path == "/yanks":
                    if set(body) - {"ecosystem", "package", "version", "day"} or not {"package", "version", "day"}.issubset(body): raise BadInput("unexpected fields")
                    eco = self.app.ecosystem(body)
                    if not valid_package(body["package"]): raise BadInput("invalid package")
                    version(eco, body["version"]); day = self.app.validate_day(body)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    release = self.app.release_for(eco, body["package"], body["version"])
                    if release is None: answer = err("unknown_release")
                    elif release.get("yanked"): answer = err("already_yanked")
                    else:
                        release["yanked"] = True
                        answer = (200, {"yank": {"ecosystem": eco, "package": body["package"], "version": release["version"], "day": day}})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 200 else None))

                if path == "/freezes":
                    exact(body, {"deployment_id", "from", "until", "day"})
                    did = self.app.path_id(body["deployment_id"]); day = self.app.validate_day(body)
                    if not is_int(body["from"]) or not is_int(body["until"]) or body["from"] < day or body["until"] < body["from"]: raise BadInput("invalid freeze")
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    dep = self.app.state["deployments"].get(did)
                    if dep is None or (caller.startswith("team:") and dep["team_id"] != caller[5:]): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("not_found", "deployment not found")))
                    freeze = {"deployment_id": did, "from": body["from"], "until": body["until"], "day": day}
                    dep.setdefault("freezes", []).append(freeze)
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, 201, {"freeze": freeze}, day=day))

                if special == "exploited":
                    if set(body) - {"day", "since"} or "day" not in body: raise BadInput("invalid exploit")
                    day = self.app.validate_day(body)
                    since = body.get("since", day)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    adv = self.app.state["advisories"][path_id]
                    if adv.get("withdrawn_day") is not None: answer = err("withdrawn")
                    elif since < adv["published_day"]: answer = err("before_publication")
                    elif adv["exploited_day"] is not None: answer = err("already_exploited")
                    else:
                        adv["exploited_day"] = since; adv["exploited_flag_day"] = day; adv["exploited_seq"] = self.app.mutation_seq(); answer = (200, {"advisory": self.app.public_advisory(adv)})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, *answer, day=day if answer[0] == 200 else None))

                if special == "scans":
                    exact(body, {"day", "packages"}); day = self.app.validate_day(body)
                    if not isinstance(body["packages"], list): raise BadInput("invalid packages")
                    packages = {}
                    for row in body["packages"]:
                        if set(row) - {"ecosystem", "package", "version"} or not {"package", "version"}.issubset(row): raise BadInput("unexpected fields")
                        eco = self.app.ecosystem(row); pkey = pkg_key(eco, row["package"])
                        if not valid_package(row["package"]) or pkey in packages: raise BadInput("duplicate package")
                        version(eco, row["version"]); packages[pkey] = row["version"]
                    if day < max(self.app.state["highest_day"] - 14, self.app.state.get("scan_floor", 0)):
                        return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    for pkey, ver in packages.items():
                        eco, pkg = pkey.split("\x00", 1)
                        if self.app.release_for(eco, pkg, ver) is None:
                            answer = err("unknown_release"); return self.send(*self.app.idem_finish(caller, key, "POST", path, body, answer))
                    dep = self.app.state["deployments"][path_id]
                    seq = self.app.mutation_seq()
                    dep["scans"].append({"day": day, "seq": seq, "packages": packages})
                    dep["packages"] = self.app.current_packages(dep)
                    dep["last_scan_day"] = max((scan["day"] for scan in dep["scans"]), default=day)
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
                    dep["changes"].append({"day": day, "seq": self.app.mutation_seq(), "criticality": crit, "windows": list(wins)})
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, 200, {"deployment": self.app.deployment_json(dep)}, day=day))

                if path == "/acceptances":
                    exact(body, {"deployment_id", "advisory_id", "until", "day"})
                    did = self.app.path_id(body["deployment_id"]); aid = self.app.path_id(body["advisory_id"])
                    day = self.app.validate_day(body)
                    if self.app.stale(day): return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("stale_time")))
                    dep = self.app.state["deployments"].get(did)
                    if dep is None or (caller.startswith("team:") and dep["team_id"] != caller[5:]):
                        return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("not_found", "deployment not found")))
                    if aid not in self.app.state["advisories"] or not any(r["deployment_id"] == did and r["advisory_id"] == aid for r in self.app.exposure_rows(as_of=day)):
                        return self.send(*self.app.idem_finish(caller, key, "POST", path, body, err("not_exposed")))
                    acceptance = {"deployment_id": did, "advisory_id": aid, "from": day, "until": body["until"], "seq": self.app.mutation_seq()}
                    self.app.state.setdefault("acceptances", []).append(acceptance)
                    return self.send(*self.app.finish_mutation(caller, key, "POST", path, body, 201, {"acceptance": {k: acceptance[k] for k in ("deployment_id", "advisory_id", "from", "until")}}, day=day))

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
                    if str(day) in self.app.state["plans"]:
                        answer = err("already_planned")
                    else:
                        plan = self.app.build_plan(day, body["slots"])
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
