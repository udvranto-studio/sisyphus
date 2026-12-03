import json
import time
from pathlib import Path


class TrajectoryLogger:
    """Full record of every thought, action and observation.

    Each event is appended to <run>.events.jsonl as it happens, so a killed run still leaves its
    history. save() writes the complete <run>.json (meta + events) and removes the event log."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.events_path = self.path.with_suffix(".events.jsonl")
        self.events: list[dict] = []
        self.meta: dict = {}
        self.listeners: list = []   # callables(event), e.g. the live terminal view

    def emit(self, kind: str, **data):
        """Notify listeners without recording the event (progress signals such as "tool started")."""
        event = {"t": round(time.time(), 2), "kind": kind, **data}
        for listener in self.listeners:
            listener(event)
        return event

    def log(self, kind: str, **data):
        event = {"t": round(time.time(), 2), "kind": kind, **data}
        self.events.append(event)
        with self.events_path.open("a") as f:
            f.write(json.dumps(event, default=str) + "\n")
        for listener in self.listeners:
            listener(event)

    def save(self):
        self.path.write_text(json.dumps({"meta": self.meta, "events": self.events},
                                        indent=2, default=str))
        self.events_path.unlink(missing_ok=True)
