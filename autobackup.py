"""
The backup, by itself: a task of the Windows Task Scheduler runs this program with
--backup, daily or weekly. No window shows; the outcome is kept for the Backup page.
"""
import contextlib
import glob
import io
import json
import os
import sys
import tempfile
import time
from xml.sax.saxutils import escape

import batch
import claude_session_port as core

TASK = "Claude Sessions backup"
STATE = os.path.join(os.path.expanduser("~"), ".claude-code-export-import-backup.json")
SCHEDULES = {
    "daily": "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>",
    "weekly": "<ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek><Sunday/></DaysOfWeek></ScheduleByWeek>",
}


def available():
    return sys.platform == "win32"


def program():
    """[program, its arguments] that start this one again."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--backup"]
    exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    gui = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gui.py")
    return [exe if os.path.isfile(exe) else sys.executable, f'"{gui}" --backup']


def task_xml(every, command, arguments):
    """At 19:00, or as soon as the computer is on after that; on battery too."""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers><CalendarTrigger>
    <StartBoundary>2026-01-01T19:00:00</StartBoundary>{SCHEDULES[every]}
  </CalendarTrigger></Triggers>
  <Principals><Principal id="Author">
    <LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel>
  </Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT6H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(command)}</Command><Arguments>{escape(arguments)}</Arguments></Exec></Actions>
</Task>"""


def schedule(every, task=TASK, command=None):
    """Create or replace the task; every: 'daily', 'weekly', or 'never' to remove it.
    Raises SystemExit when Windows refuses."""
    if every == "never":
        if scheduled(task):
            rc, said = core._run(["schtasks", "/delete", "/tn", task, "/f"], merge_stderr=True)
            if rc:
                raise SystemExit(f"[error] {said}")
        return
    fd, path = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as fh:
            fh.write(task_xml(every, *(command or program())))
        rc, said = core._run(["schtasks", "/create", "/tn", task, "/xml", path, "/f"], merge_stderr=True)
    finally:
        os.remove(path)
    if rc:
        raise SystemExit(f"[error] {said}")


def scheduled(task=TASK):
    return core._run(["schtasks", "/query", "/tn", task], merge_stderr=True)[0] == 0


def is_protected(folder):
    """Does the folder hold zips with a password? Nobody is there to type it, and
    without it they would all be written again, unprotected."""
    for z in glob.glob(os.path.join(glob.escape(folder), "*.zip")):
        try:
            if core.zip_is_encrypted(z):
                return True
        except core._UNREADABLE:
            pass
    return False


def last_run():
    """{at, status, detail} of the last automatic backup, or {}."""
    try:
        with open(STATE, encoding="utf-8") as fh:
            got = json.load(fh)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def run(folder):
    """Bring the folder up to date. status: ok, away (its drive is not there),
    protected, or failed. The folder is never created: an absent drive is no reason
    to start another backup somewhere else."""
    status, out = "ok", io.StringIO()
    if not folder or not os.path.isdir(folder):
        status = "away"
    elif is_protected(folder):
        status = "protected"
    else:
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                batch.do_export_all(core.argparse.Namespace(
                    out=folder, claude_home=None, app_store=None, with_config=False, dry_run=False, cloud=None,
                    cloud_file=None, cloud_folder=None, claude_bin=None))
            if "[warn] skipped" in out.getvalue():
                status = "failed"
        except (Exception, SystemExit) as e:
            status = "failed"
            out.write(f"\n{e}\n")
    said = [ln for ln in out.getvalue().splitlines() if ln.startswith(("[warn]", "[error]", "ERROR"))]
    with open(STATE, "w", encoding="utf-8") as fh:
        json.dump({"at": int(time.time() * 1000), "status": status, "detail": "\n".join(said)[-2000:]}, fh,
                  ensure_ascii=False)
    return 0 if status in ("ok", "away") else 1
