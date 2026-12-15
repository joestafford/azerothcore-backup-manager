"""Generate a user LaunchAgent only after a successful manual run."""
import os
from pathlib import Path
import plistlib
import shutil
import sys

home = Path.home()
executable = shutil.which('age')
if not executable or not (home / 'Backups/Restwow/Managed/last-success').exists():
    sys.exit('Install age and complete a manual fetch first.')
folder = home / 'Library/LaunchAgents'
folder.mkdir(exist_ok=True)
log = home / 'Library/Logs/wow-backup.log'
job = dict(Label='local.wow-backup', RunAtLoad=True,
           ProgramArguments=[sys.executable, str(Path(__file__).resolve().with_name('backup.py')), 'fetch'],
           EnvironmentVariables={'PATH': str(Path(executable).parent) + ':/usr/bin:/bin'},
           StartCalendarInterval=[dict(Hour=h, Minute=0) for h in (5, 11, 17, 23)],
           StandardOutPath=str(log), StandardErrorPath=str(log))
os.umask(0o077)
with (folder / 'local.wow-backup.plist').open('xb') as f:
    plistlib.dump(job, f)
