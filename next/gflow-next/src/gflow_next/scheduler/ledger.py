"""Run-level credit ledger: reserve before submit, settle on evidence, hold on unknown.

Invariant, checked under one file lock on every reserve:

    confirmed + reserved + held_unknown + amount <= cap

- `reserve`  before anything leaves the machine (quote known; refused above the cap)
- `settle`   once the backend reports the charge (accepted / completed)
- `release`  when the attempt is provably not sent (charged "no", reconcile -> not_sent)
- `hold`     when the outcome is unknown: the reservation stays counted and a reconcile
             task is written next to the ledger; only `release`/`settle` close it

Every instance re-reads ledger.json inside the lock, so two schedulers (threads or
processes) sharing one run directory can never commit more than the cap together.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ..jsonio import atomic_write_json, read_json
from .locks import file_lock
from .state import now

EntryState = Literal["reserved", "confirmed", "unknown", "released"]


class BudgetExceeded(Exception):
    def __init__(self, job_id: str, amount: int, available: int, cap: int):
        super().__init__(f"{job_id}: needs {amount} credits, {available} of {cap} left in this run")
        self.job_id, self.amount, self.available, self.cap = job_id, amount, available, cap


@dataclass(frozen=True)
class Reservation:
    key: str
    job_id: str
    amount: int


class CreditLedger:
    """Implements scheduler.BudgetLedger on a JSON file."""

    def __init__(self, path: Path, cap: int | None = None):
        self.path = Path(path)
        self.lock_path = self.path.with_name("." + self.path.name + ".lock")
        with file_lock(self.lock_path):
            data = self._read()
            if cap is not None and data.get("cap") != cap:
                data["cap"] = int(cap)
                data.setdefault("events", []).append({"at": now(), "event": "cap", "cap": int(cap)})
                self._write(data)

    # ---------------------------------------------------------------- io
    def _read(self) -> dict[str, Any]:
        if self.path.exists():
            return read_json(self.path)
        return {"kind": "credit_ledger", "schema_version": 1, "cap": 0, "entries": {}, "events": []}

    def _write(self, data: dict[str, Any]) -> None:
        atomic_write_json(self.path, data)

    @staticmethod
    def _committed(data: dict[str, Any]) -> dict[str, int]:
        out = {"confirmed": 0, "reserved": 0, "unknown": 0}
        for e in data["entries"].values():
            if e["state"] == "confirmed":
                out["confirmed"] += int(e.get("charged") or 0)
            elif e["state"] in ("reserved", "unknown"):
                out[e["state"]] += int(e["amount"])
        return out

    # ---------------------------------------------------------------- api
    def totals(self) -> dict[str, int]:
        with file_lock(self.lock_path):
            data = self._read()
        c = self._committed(data)
        used = sum(c.values())
        return {"cap": int(data["cap"]), **c, "committed": used, "available": max(0, int(data["cap"]) - used)}

    def entries(self) -> dict[str, dict[str, Any]]:
        with file_lock(self.lock_path):
            return dict(self._read()["entries"])

    def reserve(self, key: str, job_id: str, amount: int) -> Reservation:
        """Reserve `amount` for attempt `key`; idempotent for a key that is still open."""
        amount = max(0, int(amount))
        with file_lock(self.lock_path):
            data = self._read()
            entry = data["entries"].get(key)
            if entry and entry["state"] in ("reserved", "unknown"):
                return Reservation(key, entry["job_id"], int(entry["amount"]))
            if entry and entry["state"] == "confirmed":
                raise ValueError(f"attempt {key} is already settled")
            c = self._committed(data)
            available = int(data["cap"]) - sum(c.values())
            if amount > available:
                data["events"].append({"at": now(), "event": "refused", "key": key, "job_id": job_id,
                                       "amount": amount, "available": available})
                self._write(data)
                raise BudgetExceeded(job_id, amount, max(0, available), int(data["cap"]))
            data["entries"][key] = {"job_id": job_id, "state": "reserved", "amount": amount, "charged": None,
                                    "reserved_at": now()}
            self._write(data)
            return Reservation(key, job_id, amount)

    def _close(self, key: str, state: EntryState, **fields: Any) -> None:
        with file_lock(self.lock_path):
            data = self._read()
            entry = data["entries"].get(key)
            if entry is None:
                raise KeyError(f"no ledger entry {key}")
            if entry["state"] in ("confirmed", "released") and entry["state"] != state:
                raise ValueError(f"ledger entry {key} is already {entry['state']}")
            entry.update(state=state, **fields)
            entry[f"{state}_at"] = now()
            self._write(data)

    def settle(self, key: str, charged: int, *, estimated: bool = False) -> None:
        self._close(key, "confirmed", charged=max(0, int(charged)), estimated=estimated)

    def release(self, key: str, why: str = "not_sent") -> None:
        self._close(key, "released", charged=0, why=why)

    def hold(self, key: str, why: str) -> Path:
        """Keep the reservation counted (outcome unknown) and write a reconcile task."""
        self._close(key, "unknown", why=why)
        entry = self.entries()[key]
        task = self.path.parent / "reconcile" / f"{key}.json"
        atomic_write_json(task, {"kind": "reconcile_task", "key": key, "job_id": entry["job_id"],
                                 "held_credits": entry["amount"], "why": why, "created_at": now(),
                                 "resolve": "gflow-next resume <run> (re-checks the checkpoint), or the CU "
                                            "reconcile task in ui/; never resubmit before this is settled"})
        return task

    def open_unknown(self) -> list[str]:
        return [k for k, e in self.entries().items() if e["state"] == "unknown"]

    # BudgetLedger protocol (scheduler/__init__.py) -------------------------------------------
    def confirm(self, job_id: str, credits: int) -> None:
        self.settle(job_id, credits)
