"""Runs sources and feeds their records through the database merge rules."""
import logging
import traceback

from . import config, sources
from .db import Database
from .fetcher import Blocked, Control, PoliteFetcher

log = logging.getLogger(__name__)
COUNTER_KEYS = ("fetched", "new_records", "updated_records", "rejected", "duplicates", "phones_added", "invalid_phones")


def run_sources(db: Database, source_cfgs: list, settings: dict, control: Control, emit=print, filters=None):
    """Run each enabled source in order. `filters` (state/city/zip lists) are
    merged into each source's params when the source supports them."""
    config.ensure_dirs()
    db.dnc_required_days = int(settings.get("require_dnc_scrub_days") or 0)
    db.require_carrier_mobile = bool(settings.get("require_carrier_mobile"))
    db.require_mobile = bool(settings.get("require_mobile"))
    fetcher = PoliteFetcher(settings, control)
    totals = dict.fromkeys(COUNTER_KEYS, 0)
    for cfg in source_cfgs:
        if not cfg.get("enabled", True):
            continue
        if control.checkpoint():
            break
        cfg = dict(cfg, params=dict(cfg.get("params", {})))
        for k, v in (filters or {}).items():
            if v:
                cfg["params"][k] = v
        try:
            src = sources.build(cfg)
        except Exception as e:
            emit(f"[{cfg.get('name')}] cannot start: {e}")
            continue
        run_id = db.start_run(cfg.get("id"), cfg.get("name"), cfg["params"])
        counters = dict.fromkeys(COUNTER_KEYS, 0)
        ctx = sources.SourceContext(db, fetcher, control, settings, lambda m, n=cfg.get("name"): emit(f"[{n}] {m}"),
                                    config.CACHE_DIR, run_id)
        ctx.counters = counters
        emit(f"[{cfg.get('name')}] started")
        status, err = "completed", None
        seen = set()
        try:
            for i, rec in enumerate(src.run(ctx)):
                rec["source_id"] = cfg.get("id")
                rec.setdefault("source_quality", src.quality)
                try:
                    db.ingest(rec, run_id, counters, seen)
                except Exception as e:
                    log.exception("ingest failed")
                    counters["rejected"] += 1
                    db.reject(f"error: {e}", rec, run_id)
                if i % 200 == 199:
                    db.commit()
                    emit(("progress", cfg.get("name"), dict(counters)))
                if control.checkpoint():
                    status = "stopped"
                    break
        except InterruptedError:
            status = "stopped"
        except Blocked as e:
            status, err = "blocked", str(e)
            emit(f"[{cfg.get('name')}] {e}")
        except Exception as e:
            status, err = "error", f"{e}"
            log.error("source %s failed:\n%s", cfg.get("id"), traceback.format_exc())
            emit(f"[{cfg.get('name')}] ERROR: {e}")
        db.commit()
        db.finish_run(run_id, status, counters, err)
        for k in COUNTER_KEYS:
            totals[k] += counters[k]
        emit(f"[{cfg.get('name')}] {status}: fetched {counters['fetched']}, new {counters['new_records']}, "
             f"updated {counters['updated_records']}, phones {counters['phones_added']}, "
             f"duplicates {counters['duplicates']}, rejected {counters['rejected']}, invalid phones {counters['invalid_phones']}")
        emit(("progress", cfg.get("name"), dict(counters)))
    return totals
