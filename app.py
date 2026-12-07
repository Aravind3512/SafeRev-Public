"""Public read-only entrypoint; internal app.py and research workspace stay unchanged."""

import os
from pathlib import Path

from saferev.ui.public import render_public

snapshot = Path(__file__).with_name("public.json")
if snapshot.is_file():
    os.environ.setdefault("SAFEREV_PUBLIC_SNAPSHOT", str(snapshot))

if __name__ == "__main__":
    render_public()
