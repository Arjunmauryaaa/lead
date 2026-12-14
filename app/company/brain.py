"""LLM access for agents: OpenAI, Groq, or any OpenAI-compatible endpoint (Ollama, LM Studio, vLLM).
Without one, agents run in rules mode on the real data — everything still works, with less nuance."""
import json
import logging
from datetime import date, datetime

from app.config import get_settings
from app.db import SessionLocal, kv_get, kv_set

log = logging.getLogger("leadatlas.company")
settings = get_settings()


def client():
    from openai import OpenAI
    if settings.llm_base_url:
        return (OpenAI(api_key=settings.llm_api_key or "local", base_url=settings.llm_base_url),
                settings.llm_model or "llama3.1")
    if settings.openai_api_key:
        return OpenAI(api_key=settings.openai_api_key), settings.openai_model
    if settings.groq_api_key:
        return OpenAI(api_key=settings.groq_api_key, base_url="https://api.groq.com/openai/v1"), settings.groq_model
    return None, None


def provider() -> str:
    if settings.llm_base_url:
        return f"Custom ({settings.llm_model or 'llama3.1'})"
    if settings.openai_api_key:
        return f"OpenAI ({settings.openai_model})"
    if settings.groq_api_key:
        return f"Groq ({settings.groq_model})"
    return ""


def budget() -> dict:
    with SessionLocal() as db:
        b = kv_get(db, "company_llm_budget")
    today = date.today().isoformat()
    used = b.get("used", 0) if b.get("day") == today else 0
    lim = settings.company_daily_llm_calls
    n = datetime.now()
    paced = int(lim * (n.hour * 3600 + n.minute * 60 + n.second) / 86400) + 25  # even spread + small burst room
    return {"day": today, "used": used, "limit": lim, "left": max(0, min(lim, paced) - used),
            "left_today": max(0, lim - used)}


def _spend() -> None:
    b = budget()
    with SessionLocal() as db:
        kv_set(db, "company_llm_budget", {"day": b["day"], "used": b["used"] + 1})


def last_error() -> dict:
    with SessionLocal() as db:
        return kv_get(db, "llm_error")


def _blocked() -> bool:
    """After an auth/permission/model error, pause AI for 15 minutes instead of failing every call."""
    e = last_error()
    if not e.get("at"):
        return False
    from datetime import datetime, timedelta
    return datetime.fromisoformat(e["at"]) > datetime.utcnow() - timedelta(minutes=15)


def available() -> bool:
    return bool(provider()) and budget()["left"] > 0 and not _blocked()


def ask_json(system: str, user: str, temperature: float = 0.5) -> dict:
    """One JSON completion. Raises on any failure (callers fall back to rules)."""
    c, model = client()
    if not c:
        raise RuntimeError("No LLM configured")
    if budget()["left"] <= 0:
        raise RuntimeError("Daily LLM budget used up")
    _spend()
    kwargs = {}
    if not settings.llm_base_url:
        kwargs["response_format"] = {"type": "json_object"}
    try:
        resp = c.chat.completions.create(
            model=model, temperature=temperature, timeout=90,
            messages=[{"role": "system", "content": system + "\nReply with one JSON object only."},
                      {"role": "user", "content": user}], **kwargs)
    except Exception as e:  # noqa: BLE001
        code = getattr(e, "status_code", None)
        if code in (401, 403, 404, 429) and "rate limit" not in str(e).lower():
            from datetime import datetime
            body = getattr(e, "body", None)
            msg = (body.get("message") if isinstance(body, dict) else None) or getattr(e, "message", None) or str(e)
            with SessionLocal() as db:
                kv_set(db, "llm_error", {"at": datetime.utcnow().isoformat(), "code": code, "message": str(msg)[:400]})
        raise
    with SessionLocal() as db:
        if kv_get(db, "llm_error"):
            kv_set(db, "llm_error", {})
    try:
        _book_cost(resp.usage)
    except Exception:  # noqa: BLE001
        log.exception("could not book AI cost")
    text = resp.choices[0].message.content or "{}"
    text = text[text.find("{"): text.rfind("}") + 1] or "{}"
    return json.loads(text)


def _book_cost(usage) -> None:
    """Real money out: token usage × price, accumulated into one ledger line per day."""
    if not usage or settings.llm_base_url:  # local models cost nothing per call
        return
    cost = (usage.prompt_tokens * settings.llm_input_cost + usage.completion_tokens * settings.llm_output_cost) / 1e6
    from app.company.models import LedgerEntry
    ref = f"llm:{date.today().isoformat()}"
    with SessionLocal() as db:
        e = db.query(LedgerEntry).filter(LedgerEntry.ref == ref).first()
        if not e:
            e = LedgerEntry(kind="expense", amount=0.0, category="AI usage", source="llm", ref=ref,
                            note=f"{provider()} API usage {date.today().isoformat()}")
            db.add(e)
        e.amount = round((e.amount or 0) + cost, 6)
        db.commit()
