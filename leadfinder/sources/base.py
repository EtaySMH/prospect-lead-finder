"""Source plugin interface.

A source is a class with a unique `type` string and a `run(ctx)` generator
that yields candidate records (plain dicts). The engine does all merging,
phone validation, dedup, scoring and classification, so a source only has
to report what it found and where.

Record keys a source may yield:
  raw_name or first_name/last_name/middle_name, city, state, zip, county,
  occupation, business_name, brokerage, website, category, license_number,
  license_status, self_employed (1/0/None), source_url,
  phones: [{raw, type, type_basis, status, match_confidence, source_url}],
  dob + dob_source, income + income_source   (ONLY from authorized data),
  consent: {obtained_at, method, evidence}   (ONLY real, documented consent)
The engine adds source_id and source_quality from the source config.
"""


class SourceContext:
    def __init__(self, db, fetcher, control, settings, log, cache_dir, run_id):
        self.db, self.fetcher, self.control, self.settings = db, fetcher, control, settings
        self.log, self.cache_dir, self.run_id = log, cache_dir, run_id
        self.counters = None  # set by engine (fetched counter lives here)

    def stopped(self) -> bool:
        return self.control.checkpoint()


class Source:
    type = "base"
    label = "Base source"
    quality = "user"           # government | provider | business-site | user
    description = ""
    param_help: dict = {}

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.params = cfg.get("params", {})

    def run(self, ctx: SourceContext):
        raise NotImplementedError
        yield  # pragma: no cover
