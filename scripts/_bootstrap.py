"""Put ``scripts/lib`` on ``sys.path`` so ``import ad_agent_lineage`` works.

Skill scripts live outside ``scripts/`` and historically used
``importlib.util.spec_from_file_location`` loaders. Prefer appending
``scripts/lib`` (not ``scripts/``) so skill-local packages named ``lib``
(e.g. meta-ad-builder's ``scripts/lib/meta_api.py``) are not shadowed:

    _SCRIPTS_LIB = REPO_ROOT / "scripts" / "lib"
    if str(_SCRIPTS_LIB) not in sys.path:
        sys.path.append(str(_SCRIPTS_LIB))
    import ad_agent_lineage  # noqa: E402

Or, when ``scripts/`` is already on ``sys.path`` (tests/CLIs with no local
``lib`` package), import this module for the same side effect:

    import _bootstrap  # noqa: E402
    import ad_agent_lineage  # noqa: E402
"""

from __future__ import annotations

import sys
from pathlib import Path

_LIB_DIR = Path(__file__).resolve().parent / "lib"


def ensure_lib_path() -> Path:
    """Ensure ``scripts/lib`` is on ``sys.path``; return that directory."""

    lib = str(_LIB_DIR)
    if lib not in sys.path:
        # Append so skill-local ``lib/`` packages stay preferred when present.
        sys.path.append(lib)
    return _LIB_DIR


ensure_lib_path()
