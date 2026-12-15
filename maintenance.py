"""Short deployment gate; it never changes the printer's state."""
from pathlib import Path

FLAG = Path(__file__).parent / ".bot-maintenance"


def active():
    return FLAG.exists()
