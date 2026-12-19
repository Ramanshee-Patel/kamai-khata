# Project Rules

1. **Always use the virtual environment for installing packages.** The project venv lives at `D:\ramanshi-project\.venv`. Activate it before running `pip install` (or use `.venv\Scripts\python.exe -m pip install ...` directly). Never install packages into the global/system Python.
2. Run Python scripts and tools through the project venv as well, so they use the same dependencies.
3. Keep project dependencies recorded (e.g. in `requirements.txt`) whenever a package is added.
