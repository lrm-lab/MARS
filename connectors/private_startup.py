"""Pi's local startup bridge. Only invoked under explicit selection."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ledger.private_startup import private_context

if __name__ == "__main__":
    sys.stdout.write(private_context("pi", sys.argv[1], sys.argv[2]))
