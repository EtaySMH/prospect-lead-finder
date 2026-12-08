"""Source registry. Built-in sources live here; extra sources can be dropped
into the ./plugins folder as .py files (any subclass of Source with a new
`type`) and appear after restarting the app — no rebuild needed."""
import importlib.util
import logging
from pathlib import Path

from .base import Source, SourceContext  # noqa: F401
from .csv_import import CSVImport
from .fl_dbpr import FloridaDBPR
from .open_data import OpenData
from .website_roster import WebsiteRoster

log = logging.getLogger(__name__)
REGISTRY: dict[str, type[Source]] = {c.type: c for c in (FloridaDBPR, OpenData, WebsiteRoster, CSVImport)}


def load_plugins(folder: Path):
    if not folder.exists():
        return []
    loaded = []
    for f in sorted(folder.glob("*.py")):
        try:
            spec = importlib.util.spec_from_file_location(f"lf_plugin_{f.stem}", f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            for obj in vars(mod).values():
                if isinstance(obj, type) and issubclass(obj, Source) and obj is not Source and obj.type not in REGISTRY:
                    REGISTRY[obj.type] = obj
                    loaded.append(obj.type)
        except Exception:
            log.exception("Failed to load plugin %s", f)
    return loaded


def build(cfg: dict) -> Source:
    t = cfg.get("type")
    if t not in REGISTRY:
        raise ValueError(f"Unknown source type '{t}'. Known: {', '.join(REGISTRY)}")
    return REGISTRY[t](cfg)
