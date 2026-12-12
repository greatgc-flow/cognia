"""Make each worktree test its own src/ (the shared venv has an editable install of the main tree)."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent / "src"))
