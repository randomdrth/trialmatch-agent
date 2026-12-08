"""Run hooks shared by every agent in a request (from GridQueue's recorder).

Collects each tool call with the agent that made it, counts tokens per agent for the cost
estimate, and reports progress events that /match and /refine stream to the page.
No patient text is logged: tool arguments stay in memory for this request only.
"""

import json
import time
from collections import defaultdict
from typing import Callable

from agents import RunHooks


def summarize(name: str, args: dict) -> str:
    if name == "submit_profile":
        p = args.get("profile") or {}
        terms = ", ".join(p.get("search_terms") or []) or "nothing to search"
        return f"Read the profile; searching for {terms}"
    if name == "submit_assessment":
        a = args.get("assessment") or {}
        return f"Labeled {len(a.get('verdicts') or [])} criteria for {a.get('nct_id', 'a trial')}"
    if name == "submit_questions":
        n = len((args.get("questions") or {}).get("questions") or [])
        return f"Wrote {n} follow-up question{'s' if n != 1 else ''}"
    if name == "submit_review":
        r = args.get("review") or {}
        reviews = r.get("reviews") or []
        overturned = sum(not x.get("keep", True) for x in reviews)
        return f"Reviewed {len(reviews)} failed criteria for {r.get('nct_id', 'a trial')}; overturned {overturned}"
    return name


class Recorder(RunHooks):
    def __init__(self, on_event: Callable[[dict], None] | None = None):
        self.tool_calls: list[dict] = []
        self.notes: list[str] = []
        self.tokens = defaultdict(lambda: {"input": 0, "output": 0, "requests": 0})
        self._t0 = time.monotonic()
        self._on_event = on_event

    def elapsed(self) -> float:
        return round(time.monotonic() - self._t0, 2)

    def emit(self, event: dict) -> None:
        """A broken listener (e.g. the page closed) must never stop the pipeline."""
        if self._on_event is None:
            return
        try:
            self._on_event({**event, "t": self.elapsed()})
        except Exception:  # noqa: BLE001
            pass

    def stage(self, stage: str, status: str, **data) -> None:
        self.emit({"type": "stage", "stage": stage, "status": status, **data})

    async def on_agent_start(self, context, agent) -> None:
        self.emit({"type": "agent", "agent": agent.name})

    async def on_tool_end(self, context, agent, tool, result) -> None:
        try:
            args = json.loads(getattr(context, "tool_arguments", None) or "{}")
        except json.JSONDecodeError:
            args = {}
        summary = summarize(tool.name, args)
        self.tool_calls.append({"agent": agent.name, "name": tool.name, "summary": summary, "t": self.elapsed()})
        self.emit({"type": "tool", "agent": agent.name, "name": tool.name, "summary": summary})

    async def on_llm_end(self, context, agent, response) -> None:
        usage = getattr(response, "usage", None)
        if usage:
            t = self.tokens[agent.name.split(" ")[0]]   # "Matcher NCT..." counts as "Matcher"
            t["input"] += usage.input_tokens or 0
            t["output"] += usage.output_tokens or 0
            t["requests"] += 1

    def note(self, who: str, message: str) -> None:
        self.notes.append(f"{who}: {message}")
        self.emit({"type": "note", "agent": who, "message": message})

    def token_summary(self) -> dict:
        return {"by_agent": {k: dict(v) for k, v in self.tokens.items()},
                "input": sum(t["input"] for t in self.tokens.values()),
                "output": sum(t["output"] for t in self.tokens.values()),
                "requests": sum(t["requests"] for t in self.tokens.values())}
