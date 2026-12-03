"""Trusted bundled modules. No dynamic code installation or external plugin execution."""
from . import finance

MODULES = {finance.ID: finance}
MERGE_TABLES = tuple(t for module in MODULES.values() for t in module.TABLES)

def manifests():
    return [module.MANIFEST for module in MODULES.values()]

def validate(conn):
    for module in MODULES.values():
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (module.TABLES[0],)).fetchone():
            module.validate(conn)
