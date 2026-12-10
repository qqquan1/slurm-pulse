import os
import sys
from pathlib import Path

# Never touch the developer's real credential store during tests.  Tests that
# exercise keyring behaviour install a fake keyring and re-enable it.
os.environ.setdefault("SLURM_PULSE_DISABLE_KEYRING", "1")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
