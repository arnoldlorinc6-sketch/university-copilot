"""Task Scheduler 2.0 adapter. No Neptun imports, credentials or shell interpolation."""
import base64
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

from companion.registration_presets import PresetError, task_name, valid_id


# Constant script; all variable values arrive as JSON on stdin, never executable text.
# preview constructs the same native definition but does NOT register any task.
SCRIPT = r'''
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = New-Object System.Text.UTF8Encoding
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding
$created = $false
try {
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
    if ($request.id -notmatch '^[0-9a-f]{32}$') { throw 'identifier' }
    $taskName = 'UniversityCopilot-Registration-' + $request.id
    $service = New-Object -ComObject 'Schedule.Service'
    $service.Connect()
    $folder = $service.GetFolder('\')
    $currentSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    function Assert-CurrentOwner($definition) {
        $ownerSid = $definition.Principal.UserId
        if ($ownerSid -notmatch '^S-1-') {
            $account = New-Object System.Security.Principal.NTAccount($ownerSid)
            $ownerSid = $account.Translate([System.Security.Principal.SecurityIdentifier]).Value
        }
        if ($ownerSid -ne $currentSid -or $definition.Principal.LogonType -ne 3) { throw 'owner' }
    }
    if ($request.operation -eq 'delete') {
        try { $existing = $folder.GetTask($taskName) }
        catch { if ($_.Exception.HResult -ne -2147024894) { throw }; $existing = $null }
        if ($null -ne $existing) {
            $existing.Enabled = $false
            $folder.DeleteTask($taskName, 0)
        }
        @{ok=$true} | ConvertTo-Json -Compress
        exit 0
    }
    if ($request.operation -eq 'inspect') {
        Assert-CurrentOwner $folder.GetTask($taskName).Definition
        @{ok=$true; xml=$folder.GetTask($taskName).Xml} | ConvertTo-Json -Compress
        exit 0
    }
    if ($request.operation -notin @('create', 'preview')) { throw 'operation' }
    $definition = $service.NewTask(0)
    $definition.RegistrationInfo.Description = 'University Copilot authorized registration preset'
    $definition.Principal.UserId = $currentSid
    $definition.Principal.LogonType = 3
    $definition.Principal.RunLevel = 0
    $settings = $definition.Settings
    $settings.Enabled = $true
    $settings.WakeToRun = $true
    $settings.StartWhenAvailable = $true
    $settings.MultipleInstances = 2
    $settings.DisallowStartIfOnBatteries = $false
    $settings.StopIfGoingOnBatteries = $false
    $settings.RunOnlyIfIdle = $false
    $settings.ExecutionTimeLimit = 'PT2H'
    $settings.DeleteExpiredTaskAfter = 'PT1H'
    $trigger = $definition.Triggers.Create(1)
    $trigger.StartBoundary = $request.wake
    $trigger.EndBoundary = $request.end
    $trigger.Enabled = $true
    $action = $definition.Actions.Create(0)
    $action.Path = $request.executable
    $action.Arguments = $request.arguments
    $action.WorkingDirectory = $request.directory
    if ($request.operation -eq 'create') {
        $null = $folder.RegisterTaskDefinition($taskName, $definition, 2, $definition.Principal.UserId, $null, 3)
        $created = $true
        $definition = $folder.GetTask($taskName).Definition
    }
    if (-not $definition.Settings.WakeToRun -or $definition.Principal.LogonType -ne 3) { throw 'verification' }
    Assert-CurrentOwner $definition
    @{ok=$true; xml=$definition.XmlText} | ConvertTo-Json -Compress
} catch {
    if ($created) { try { $folder.DeleteTask($taskName, 0) } catch {} }
    @{ok=$false} | ConvertTo-Json -Compress
    exit 1
}
'''


class WindowsRegistrationTaskScheduler:
    def __init__(self, executable=None, script=None, runner=None):
        executable = Path(executable or sys.executable).resolve()
        # Keep the GUI visible in the logged-in desktop without a console window.
        if executable.name.lower() == 'python.exe' and executable.with_name('pythonw.exe').exists():
            executable = executable.with_name('pythonw.exe')
        self.executable = str(executable)
        self.script = str(Path(script or Path(__file__).resolve().parents[1] / 'neptun_app.py').resolve())
        self.runner = runner or self._run

    def spec(self, preset):
        return dict(id=preset.id, executable=self.executable,
                    arguments=subprocess.list2cmdline([self.script, '--resume-registration-preset', valid_id(preset.id)]),
                    directory=str(Path(self.script).parent),
                    wake=datetime.fromtimestamp(preset.wake, timezone.utc).isoformat(),
                    end=datetime.fromtimestamp(preset.target + 31, timezone.utc).isoformat())

    def _run(self, request):
        if os.name != 'nt':
            raise PresetError('Windows Task Scheduler is required for persistent presets.')
        executable = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        try:
            result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-EncodedCommand',
                                    base64.b64encode(SCRIPT.encode('utf-16le')).decode('ascii')],
                input=json.dumps(request), text=True, encoding='utf-8', capture_output=True,
                timeout=25, creationflags=subprocess.CREATE_NO_WINDOW)
            data = json.loads(result.stdout.lstrip('\ufeff'))
            if result.returncode or data.get('ok') is not True:
                raise ValueError()
            return data
        except Exception:
            raise PresetError('Windows task operation failed. Check Task Scheduler access and service availability; the preset is not safely scheduled.') from None

    def verify(self, xml, spec):
        try:
            root = ET.fromstring(xml)
            ns = {'t': 'http://schemas.microsoft.com/windows/2004/02/mit/task'}
            def value(path):
                node = root.find(path, ns)
                return node.text if node is not None else None
            expected = {'t:Settings/t:WakeToRun': 'true', 't:Settings/t:StartWhenAvailable': 'true',
                        't:Settings/t:MultipleInstancesPolicy': 'IgnoreNew', 't:Settings/t:Enabled': 'true',
                        't:Settings/t:DisallowStartIfOnBatteries': 'false', 't:Settings/t:StopIfGoingOnBatteries': 'false',
                        't:Settings/t:ExecutionTimeLimit': 'PT2H', 't:Settings/t:DeleteExpiredTaskAfter': 'PT1H',
                        't:Principals/t:Principal/t:LogonType': 'InteractiveToken',
                        't:Principals/t:Principal/t:RunLevel': 'LeastPrivilege',
                        't:Actions/t:Exec/t:Command': spec['executable'],
                        't:Actions/t:Exec/t:Arguments': spec['arguments'],
                        't:Actions/t:Exec/t:WorkingDirectory': spec['directory'],
                        't:Triggers/t:TimeTrigger/t:Enabled': 'true'}
            if any(value(path) != wanted for path, wanted in expected.items()):
                raise ValueError()
            if len(root.find('t:Triggers', ns)) != 1 or len(root.find('t:Actions', ns)) != 1:
                raise ValueError()
            if root.find('.//t:Repetition', ns) is not None or root.find('.//t:RestartOnFailure', ns) is not None:
                raise ValueError()
            for tag, key in (('StartBoundary', 'wake'), ('EndBoundary', 'end')):
                if datetime.fromisoformat(value('t:Triggers/t:TimeTrigger/t:' + tag)) != datetime.fromisoformat(spec[key]):
                    raise ValueError()
            if not value('t:Principals/t:Principal/t:UserId'):
                raise ValueError()
        except Exception:
            raise PresetError('The Windows task did not verify as a one-shot interactive wake task. Preset was not armed.') from None

    def create(self, preset):
        spec = self.spec(preset)
        try:
            data = self.runner(dict(spec, operation='create'))
            self.verify(data['xml'], spec)
        except Exception:
            try:
                self.delete(preset.id)
            except Exception:
                pass
            raise PresetError('Windows wake task creation or verification failed. Check Task Scheduler; no closed-app execution is authorized.') from None

    def inspect(self, preset):
        data = self.runner(dict(id=valid_id(preset.id), operation='inspect'))
        self.verify(data['xml'], self.spec(preset))

    def delete(self, preset_id):
        self.runner(dict(id=valid_id(preset_id), operation='delete'))

    def preview(self, preset):
        """Native COM integration check: construct and validate only, never register."""
        spec = self.spec(preset)
        data = self.runner(dict(spec, operation='preview'))
        self.verify(data['xml'], spec)
        return data['xml']
