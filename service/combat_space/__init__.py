"""Pure continuous geometry, consuming the approved combat_rules contracts.

Only this package's ignored .deps directory may be added to the import path. No
engine, bridge, RNG, model or persistence module is imported by this package.
"""
from pathlib import Path
import sys

_deps = Path(__file__).resolve().parent / '.deps'
if _deps.is_dir() and str(_deps) not in sys.path:
    sys.path.insert(0, str(_deps))

APPROVED_BASELINE = 'sha256:7687cc1cec85c19b337dec38af10e027263008a7723825fcb9e30d958906ddfa'
SPATIAL_VERSION = '1.2.0'

