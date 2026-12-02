"""Check the selected runtime without constructing Tk or opening devices."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from zscan.runtime import check_dependencies

if __name__ == "__main__":
    check_dependencies()
