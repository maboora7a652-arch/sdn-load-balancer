"""Compatibility entry point for the adopted dashboard on port 8081."""
import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().parent / "dashboard" / "serve.py"),
                   run_name="__main__")
