"""
The migration scripts are not a package: make scripts/migration importable.
"""

import sys
from pathlib import Path

MIGRATION_DIR = Path(__file__).resolve().parents[2] / "scripts" / "migration"
if str(MIGRATION_DIR) not in sys.path:
    sys.path.insert(0, str(MIGRATION_DIR))
