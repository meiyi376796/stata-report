#!/usr/bin/env python3
"""Run a Stata batch job and derive completion status from log files.

Invokes Stata with /e on Windows and -b on macOS/Linux. Wraps the input do-file in
a temporary do-file that inserts `capture log close` before `log using` commands
(when no close appears in the preceding lines) and at end of file. Exit status is
determined by log contents.

Exit codes:
  0  Batch log contains 'end of do-file' and no r() error lines were found.
  1  r() error lines found or 'end of do-file' marker missing.
  2  Stata executable or do-file not found, file access failed, invalid arguments, or process failed to start.
  3  Execution exceeded timeout.
"""
from __future__ import annotations

import argparse
import glob
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

R_ERR = re.compile(r"\br\((\d+)\);")
TAG = re.compile(r"\{[^{}]*\}")


def find_stata(extra: str | None = None) -> list[str]:
    if extra:
        p = Path(extra).expanduser()
        return [str(p.resolve())] if p.is_file() else []

    out: list[str] = []
    for name in ("stata-mp", "stata-se", "stata-be", "stata"):
        p = shutil.which(name)
        if p and p not in out:
            out.append(p)

    pats: list[str] = []
    if sys.platform == "darwin":
        # Lowercase console binaries only; capitalized names are GUI launchers.
        pats = [
            "/Applications/Stata*/Stata*.app/Contents/MacOS/stata-*",
            "/Applications/Stata*/Contents/MacOS/stata-*",
        ]
    elif sys.platform.startswith("win"):
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            root = os.environ.get(env)
            if root:
                for exe in ("StataMP-64.exe", "StataSE-64.exe", "StataBE-64.exe",
                            "Stata-64.exe", "StataMP.exe"):
                    pats.append(os.path.join(root, "Stata*", exe))
    else:
        pats = ["/usr/local/stata*/stata-mp", "/usr/local/stata*/stata-se",
                "/usr/local/stata*/stata-be", "/usr/local/stata*/stata",
                "/opt/stata*/stata-mp", "/opt/stata*/stata-se"]

    for pat in pats:
        for p in sorted(glob.glob(pat)):
            if os.path.isfile(p) and p not in out:
                out.append(p)

    # Windows fallback: resolve Stata Start Menu shortcuts (.lnk) for custom install paths
    if sys.platform.startswith("win") and not out:
        ps = (
            "$sh = New-Object -ComObject WScript.Shell; "
            "$roots = @("
            "(Join-Path $env:ProgramData 'Microsoft\\Windows\\Start Menu\\Programs'), "
            "(Join-Path $env:APPDATA 'Microsoft\\Windows\\Start Menu\\Programs')"
            "); "
            "foreach ($r in $roots) { "
            "  if (Test-Path $r) { "
            "    Get-ChildItem -Path $r -Recurse -Filter '*Stata*.lnk' -ErrorAction SilentlyContinue | "
            "    ForEach-Object { try { $t = $sh.CreateShortcut($_.FullName).TargetPath; if ($t) { Write-Output $t } } catch {} } "
            "  } "
            "}"
        )
        try:
            cp = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, text=True, timeout=10,
            )
            for line in cp.stdout.splitlines():
                cand = line.strip()
                if (
                    cand
                    and os.path.isfile(cand)
                    and re.search(r"stata[^\\/]*\.exe$", cand, flags=re.I)
                    and cand not in out
                ):
                    out.append(cand)
        except Exception:
            pass

    return out


def read_do(path: Path) -> str:
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def make_wrapper(text: str) -> str:
    """Insert capture log close before log using and at end of file."""
    lines = text.splitlines()
    out: list[str] = []
    for ln in lines:
        if re.match(r"^\s*log\s+using\b", ln, flags=re.I):
            if "log close" not in "\n".join(out[-4:]):
                out.append("capture log close")
        out.append(ln)
    out.extend(["", "capture log close"])
    return "\n".join(out) + "\n"


def strip_tags(s: str) -> str:
    prev = None
    while prev != s:
        prev = s
        s = TAG.sub("", s)
    return s


def log_issues(path: Path) -> tuple[list[str], bool]:
    if not path.is_file():
        return [], False
    text = strip_tags(path.read_bytes().decode("utf-8", errors="replace"))
    lines = text.splitlines()
    errs: list[str] = []
    for i, ln in enumerate(lines):
        st = ln.lstrip()
        if st.startswith(".") or st.startswith("*"):
            continue
        m = R_ERR.search(ln)
        if m:
            ctx = "\n".join(x for x in lines[max(0, i - 3):i + 1] if x.strip())
            errs.append(f"{path.name}: r({m.group(1)}) -> {ctx}")
    reached_end = "end of do-file" in "\n".join(lines[-50:])
    return errs, reached_end


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Run a Stata do-file in batch mode and determine completion from log files",
        epilog="Exit codes: 0=completed without r() errors, 1=r() error or missing end-of-do-file marker, 2=executable, file access or argument error, 3=timeout",
    )
    ap.add_argument("do", nargs="?", help="Path to .do file")
    ap.add_argument("--exe", help="Explicit Stata console executable path")
    ap.add_argument("--cwd", help="Working directory (default: .do file's folder)")
    ap.add_argument("--timeout", type=float, default=600, help="Timeout seconds (default: 600)")
    ap.add_argument("--list", action="store_true", help="List discovered Stata executables and exit")
    args = ap.parse_args()

    if args.list:
        exes = find_stata(args.exe)
        if exes:
            for e in exes:
                print(e)
            return 0
        print("NOTE: No Stata executable found.", file=sys.stderr)
        return 2

    if args.timeout <= 0:
        ap.error("--timeout must be greater than 0")
    if not args.do:
        ap.error("provide a .do file path, or use --list")
    do = Path(args.do).expanduser().resolve()
    if not do.is_file():
        print(f"ERROR: Do-file not found: {do}", file=sys.stderr)
        return 2
    exes = find_stata(args.exe)
    if not exes:
        print("ERROR: Stata executable not found; specify --exe or run in Stata GUI.", file=sys.stderr)
        return 2

    do_dir = do.parent
    cwd = Path(args.cwd).expanduser().resolve() if args.cwd else do_dir
    wrap = None
    try:
        cwd.mkdir(parents=True, exist_ok=True)
        text = read_do(do)
        if re.search(r"^\s*exit\s*,\s*STATA\b", text, flags=re.I | re.M):
            print("NOTE: do-file contains 'exit, STATA', which terminates Stata before end-of-wrapper commands.", file=sys.stderr)

        fd, wname = tempfile.mkstemp(prefix="stata_wrap_", suffix=".do", dir=str(do_dir))
        os.close(fd)
        wrap = Path(wname)
        wrap.write_text(make_wrapper(text), encoding="utf-8", newline="\n")
        batch_log = cwd / f"{do.stem}.batch.log"
        wrapper_stem = wrap.stem

        watch_dirs = list({cwd, do_dir})
        before: dict[str, int] = {}
        for d in watch_dirs:
            for ext in ("*.smcl", "*.log"):
                for p in d.glob(ext):
                    before[str(p.resolve())] = p.stat().st_mtime_ns
    except OSError as e:
        if wrap is not None:
            wrap.unlink(missing_ok=True)
        print(f"ERROR: {e}", file=sys.stderr)
        return 2

    exe = exes[0]
    flag = "/e" if sys.platform.startswith("win") else "-b"
    timed_out = False
    try:
        subprocess.run([exe, flag, "do", str(wrap)], cwd=str(cwd),
                       timeout=args.timeout, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except subprocess.TimeoutExpired:
        timed_out = True
    except OSError as e:
        print(f"ERROR: Failed to start Stata: {e}", file=sys.stderr)
        return 2
    finally:
        wrap.unlink(missing_ok=True)

    # Rename wrapper batch log to <do_stem>.batch.log.
    raw_candidates = [cwd / f"{wrapper_stem}.log", do_dir / f"{wrapper_stem}.log"]
    raw_batch_log = next((p for p in raw_candidates if p.is_file()), cwd / f"{wrapper_stem}.log")
    if raw_batch_log.is_file():
        try:
            if batch_log.exists():
                batch_log.unlink()
            raw_batch_log.replace(batch_log)
        except OSError:
            batch_log = raw_batch_log

    changed_logs: list[Path] = []
    for d in watch_dirs:
        for ext in ("*.smcl", "*.log"):
            for p in d.glob(ext):
                rp = p.resolve()
                if rp == batch_log.resolve() or rp == raw_batch_log.resolve():
                    continue
                if p.stem == wrapper_stem or p.name.startswith("stata_wrap_"):
                    continue
                if str(rp) not in before or p.stat().st_mtime_ns != before[str(rp)]:
                    changed_logs.append(rp)
    changed_logs = sorted(set(changed_logs))

    errors: list[str] = []
    _, batch_reached_end = log_issues(batch_log)
    for lp in [batch_log] + changed_logs:
        errs, _ = log_issues(lp)
        errors.extend(errs)

    if errors:
        for e in errors[:15]:
            print(f"ERROR: {e}", file=sys.stderr)
    ok = batch_reached_end and not errors
    if not ok and not errors and not timed_out:
        print(f"ERROR: 'end of do-file' marker missing in {batch_log}", file=sys.stderr)

    for lp in sorted(changed_logs, key=lambda p: (p.suffix.lower() != ".smcl", str(p))):
        print(f"LOG: {lp}")
    print(f"BATCH_LOG: {batch_log.resolve()}")
    if timed_out:
        print(f"ERROR: Execution exceeded timeout ({args.timeout}s)", file=sys.stderr)
        print("STATUS: TIMEOUT")
        return 3
    print("STATUS: OK" if ok else "STATUS: FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
