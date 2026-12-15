"""Generate a user LaunchAgent only after a successful manual run."""
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys

home = Path.home()
executable = shutil.which('age')
if not executable:
    sys.exit('Install age first.')
manager = Path(__file__).resolve().with_name('backup.py')
# A verified manual archive can bootstrap scheduling before the first daily run.
# Keep the daily freshness check and last-success timestamp in fetch.
if not (home / 'Backups/Restwow/Managed/last-success').exists():
    subprocess.run([sys.executable, str(manager), 'verify'], check=True)
folder = home / 'Library/LaunchAgents'
folder.mkdir(exist_ok=True)
log = home / 'Library/Logs/wow-backup.log'
job = dict(Label='local.wow-backup', RunAtLoad=True,
           ProgramArguments=[sys.executable, str(manager), 'fetch'],
           EnvironmentVariables={'PATH': str(Path(executable).parent) + ':/usr/bin:/bin'},
           StartCalendarInterval=[dict(Hour=h, Minute=0) for h in (5, 11, 17, 23)],
           StandardOutPath=str(log), StandardErrorPath=str(log))
os.umask(0o077)
with (folder / 'local.wow-backup.plist').open('xb') as f:
    plistlib.dump(job, f)
