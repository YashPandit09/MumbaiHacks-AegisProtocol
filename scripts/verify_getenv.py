from pathlib import Path

found_any = False
for py_file in sorted(Path("backend").rglob("*.py")):
    text = py_file.read_text(encoding="utf-8", errors="replace")
    for i, line in enumerate(text.splitlines(), 1):
        if "os.getenv" in line or "os.environ" in line:
            print(f"{py_file}:{i}: {line.strip()}")
            found_any = True

text = Path("main.py").read_text(encoding="utf-8", errors="replace")
for i, line in enumerate(text.splitlines(), 1):
    if "os.getenv" in line or "os.environ" in line:
        print(f"main.py:{i}: {line.strip()}")
        found_any = True

if not found_any:
    print("OK: No os.getenv/os.environ calls remain in backend/ or main.py")
