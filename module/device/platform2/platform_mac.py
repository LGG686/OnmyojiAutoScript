import json
import os
import subprocess
import time
import typing as t

import psutil

from module.base.decorator import del_cached_property, run_once
from module.base.timer import Timer
from module.device.platform2.emulator_mac import (
    Emulator,
    EmulatorInstance,
    EmulatorManager,
    normalize_app_path,
)
from module.device.platform2.platform_base import PlatformBase
from module.logger import logger


class EmulatorUnknown(Exception):
    pass


class PlatformMac(PlatformBase, EmulatorManager):
    def find_emulator_instance(
        self,
        serial: str,
        name: str = None,
        path: str = None,
        emulator: str = None,
    ) -> t.Optional[EmulatorInstance]:
        if serial == 'auto' and self.all_emulator_instances:
            instances = self.all_emulator_instances
            if name:
                for inst in instances:
                    if inst.name == name:
                        logger.hr('Emulator instance', level=2)
                        logger.info(f'Found macOS emulator instance by saved name for auto serial: {inst}')
                        return inst
            resolved_serial = getattr(self, 'serial', '')
            if resolved_serial and resolved_serial != 'auto':
                for inst in instances:
                    if inst.serial == resolved_serial:
                        logger.hr('Emulator instance', level=2)
                        logger.info(f'Found macOS emulator instance by resolved serial for auto serial: {inst}')
                        return inst
            instance = next((inst for inst in instances if inst.MuMuPlayer12_id == 0), instances[0])
            logger.hr('Emulator instance', level=2)
            logger.info(f'Found default macOS emulator instance for auto serial: {instance}')
            return instance
        return super().find_emulator_instance(
            serial=serial,
            name=name,
            path=path,
            emulator=emulator,
        )

    @staticmethod
    def _is_app_running(app_path: str) -> bool:
        target = normalize_app_path(app_path)
        if not target:
            return False
        for proc in psutil.process_iter():
            try:
                exe = proc.exe()
                name = proc.name()
            except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
                continue
            if exe and normalize_app_path(exe) == target and name in ('MuMuPlayer', 'MuMu模拟器Pro'):
                return True
        return False

    @staticmethod
    def _iter_emulator_vm_procs(idx: int):
        idx_str = str(idx)
        for proc in psutil.process_iter():
            try:
                if proc.name() != 'MuMuEmulator':
                    continue
                cmdline = proc.cmdline()
            except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
                continue
            if '--index' in cmdline:
                pos = cmdline.index('--index')
                if pos + 1 < len(cmdline) and cmdline[pos + 1] == idx_str:
                    yield proc
            elif idx == 0:
                yield proc

    @classmethod
    def _is_emulator_vm_running(cls, idx: int) -> bool:
        return any(True for _ in cls._iter_emulator_vm_procs(idx))

    @classmethod
    def _start_vm_via_applescript(cls, app_path: str, idx: int) -> bool:
        """
        Fallback for community/guest macOS MuMu builds where `mumutool` returns 42004 (invalidUser):
        activate MuMuPlayer manager window and click the Start button on row (idx + 1).
        """
        if cls._is_emulator_vm_running(idx):
            return True

        row_num = idx + 1
        activate_jxa = (
            'ObjC.import("AppKit");'
            'const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier($("com.netease.mumu.nemux"));'
            'if (apps.count > 0) { apps.objectAtIndex(0).activateWithOptions(3); }'
        )
        script = f'''
tell application "System Events"
    if exists process "MuMuPlayer" then
        tell process "MuMuPlayer"
            if (count of windows) >= 1 then
                try
                    set tbl to table 1 of scroll area 1 of window 1
                    if (count of rows of tbl) >= {row_num} then
                        set u to UI element 1 of row {row_num} of tbl
                        set statusName to ""
                        try
                            set statusName to (name of button 1 of u) as text
                        end try
                        if statusName does not contain "未开机" and statusName is not "" and statusName is not "missing value" then
                            return "already_active:" & statusName
                        end if
                        set targetBtn to missing value
                        set minX to 999999
                        repeat with b in (every button of u)
                            try
                                set sz to size of b
                                set pos to position of b
                                if (item 1 of sz) <= 50 and (item 1 of pos) < minX then
                                    set minX to (item 1 of pos)
                                    set targetBtn to b
                                end if
                            end try
                        end repeat
                        if targetBtn is not missing value then
                            click targetBtn
                            return "clicked"
                        end if
                    end if
                end try
            end if
        end tell
    end if
end tell
return "retry"
'''
        logger.info(f'Fallback to AppleScript UI launch for MuMu instance {idx} (row {row_num})')
        out = 'timeout'
        for _ in range(20):
            if cls._is_emulator_vm_running(idx):
                return True
            try:
                subprocess.run(
                    ['osascript', '-l', 'JavaScript', '-e', activate_jxa],
                    capture_output=True,
                    timeout=3,
                )
                time.sleep(0.5)
                res = subprocess.run(
                    ['osascript', '-e', script],
                    capture_output=True,
                    text=True,
                    encoding='utf-8',
                    errors='replace',
                    timeout=5,
                )
                out = ((res.stdout or '') + (res.stderr or '')).strip()
                if out == 'clicked' or out.startswith('already_active'):
                    logger.info(f'AppleScript MuMu launch result: {out}')
                    break
            except Exception as e:
                logger.warning(f'AppleScript MuMu launch step warning: {e}')
        else:
            logger.warning(f'AppleScript MuMu launch ended with: {out}')

        wait_vm = Timer(10).start()
        while not wait_vm.reached():
            if cls._is_emulator_vm_running(idx):
                return True
            time.sleep(0.5)
        return cls._is_emulator_vm_running(idx)

    @staticmethod
    def _run_mumutool(mumutool: str, *args: str, timeout: int = 20) -> tuple[int, str]:
        cmd = [mumutool, *map(str, args)]
        logger.info(f'Execute: {cmd}')
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=timeout,
            )
            output = (res.stdout or '') + (res.stderr or '')
            output = output.strip()
            if output:
                try:
                    payload = json.loads(output)
                    if isinstance(payload, dict) and payload.get('errcode') == 42004:
                        logger.info(
                            'MuMuPlayer Mac mumutool returned errcode 42004 (no account login); '
                            'will use native UI fallback when needed'
                        )
                except ValueError:
                    pass
            return res.returncode, output
        except subprocess.TimeoutExpired:
            logger.warning(f'TimeoutExpired when calling {cmd}')
            return -1, 'TimeoutExpired'
        except OSError as e:
            logger.error(f'OSError when calling {cmd}: {e}')
            return -1, str(e)

    def _emulator_start(self, instance: EmulatorInstance):
        """
        Start a macOS emulator instance without outer retry loop.
        """
        if instance not in Emulator.MuMuPlayerFamily:
            raise EmulatorUnknown(f'Cannot start an unknown macOS emulator instance: {instance}')

        idx = instance.MuMuPlayer12_id if instance.MuMuPlayer12_id is not None else 0
        if self._is_emulator_vm_running(idx):
            logger.info(f'MuMuEmulator instance {idx} is already running')
            return

        quiet = bool(
            self.config.script.device.emulator_window_minimize
            or self.config.script.device.run_background_only
        )

        if not self._is_app_running(instance.path):
            open_cmd = ['open']
            if quiet:
                open_cmd += ['-g', '-j']
            open_cmd += ['-a', instance.path]
            logger.info(f'Execute: {open_cmd}')
            subprocess.run(open_cmd, check=False)

            wait_app = Timer(15).start()
            while not wait_app.reached():
                if self._is_app_running(instance.path):
                    break
                time.sleep(0.5)
            time.sleep(1.5)

        mumutool = instance.emulator.mumutool_path
        used_mumutool = False
        if os.path.isfile(mumutool):
            for _ in range(3):
                code, out = self._run_mumutool(mumutool, 'open', str(idx))
                if code == 0 and '"errcode"' not in out:
                    used_mumutool = True
                    break
                if '42004' in out:
                    break
                time.sleep(1.0)

        if used_mumutool:
            wait_vm = Timer(5).start()
            while not wait_vm.reached():
                if self._is_emulator_vm_running(idx):
                    return
                time.sleep(0.5)

        if not self._is_emulator_vm_running(idx):
            self._start_vm_via_applescript(instance.path, idx)

    def _emulator_stop(self, instance: EmulatorInstance):
        """
        Stop a macOS emulator instance without outer retry loop.
        """
        if instance not in Emulator.MuMuPlayerFamily:
            raise EmulatorUnknown(f'Cannot stop an unknown macOS emulator instance: {instance}')

        idx = instance.MuMuPlayer12_id if instance.MuMuPlayer12_id is not None else 0
        if not self._is_emulator_vm_running(idx):
            return

        mumutool = instance.emulator.mumutool_path
        if self._is_app_running(instance.path) and os.path.isfile(mumutool):
            code, out = self._run_mumutool(mumutool, 'close', str(idx), timeout=30)
            if code == 0 and '"errcode"' not in out:
                wait_stop = Timer(5).start()
                while not wait_stop.reached():
                    if not self._is_emulator_vm_running(idx):
                        return
                    time.sleep(0.5)

        for proc in list(self._iter_emulator_vm_procs(idx)):
            try:
                logger.info(f'Gracefully quitting MuMuEmulator instance {idx} (PID={proc.pid})')
                subprocess.run(
                    [
                        'osascript', '-l', 'JavaScript', '-e',
                        'ObjC.import("AppKit");'
                        'const apps = $.NSRunningApplication.runningApplicationsWithBundleIdentifier($("com.netease.mumu.nemux.emulator"));'
                        f'for (let i = 0; i < apps.count; i++) {{ if (apps.objectAtIndex(i).processIdentifier === {proc.pid}) apps.objectAtIndex(i).terminate; }}'
                    ],
                    capture_output=True,
                    timeout=5,
                )
                proc.wait(timeout=6)
            except (psutil.NoSuchProcess, psutil.TimeoutExpired, psutil.AccessDenied, OSError, subprocess.SubprocessError):
                try:
                    if proc.is_running():
                        proc.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                    pass

    def _emulator_function_wrapper(self, func: callable) -> bool:
        try:
            if self.emulator_instance is None:
                logger.error('No emulator instance found on macOS')
                return False
            func(self.emulator_instance)
            return True
        except EmulatorUnknown as e:
            logger.error(e)
        except Exception as e:
            logger.exception(e)

        logger.error(f'Emulator function {func.__name__}() failed')
        return False

    def _refresh_instance_serial(self) -> str:
        inst = self.emulator_instance
        if inst is None:
            return getattr(self, 'serial', '')
        try:
            for fresh in Emulator(inst.path).iter_instances():
                if fresh.name == inst.name and fresh.serial != inst.serial:
                    logger.info(f'MuMu Mac dynamic ADB port updated: {inst.serial} -> {fresh.serial}')
                    object.__setattr__(inst, 'serial', fresh.serial)
                    break
        except Exception:
            pass
        if getattr(self, 'serial', '') != inst.serial:
            self.serial = inst.serial
            del_cached_property(self, 'adb')
        return inst.serial

    def emulator_start_watch(self) -> bool:
        """
        Wait until the macOS emulator ADB daemon and game package are ready.
        """
        logger.hr('Emulator start', level=2)
        serial = self._refresh_instance_serial()

        def adb_connect():
            nonlocal serial
            serial = self._refresh_instance_serial()
            m = self.adb_client.connect(serial)
            if 'connected' in m:
                return True
            if any(err in m for err in ('(10061)', 'Connection refused', '(61)', '(111)', 'failed to connect')):
                return False
            return False

        @run_once
        def show_online(m):
            logger.info(f'Emulator online: {m}')

        @run_once
        def show_ping(m):
            logger.info(f'Command ping: {m}')

        @run_once
        def show_package(m):
            logger.info(f'Found onmyoji packages: {m}')

        interval = Timer(1).start()
        timeout = Timer(120).start()
        while True:
            interval.wait()
            interval.reset()
            if timeout.reached():
                logger.warning('Emulator start timeout')
                return False

            try:
                logger.info(f'Try to connect emulator, remain[{timeout.remain():.1f}s]')
                devices = self.list_device().select(serial=serial)
                if devices:
                    device = devices.first_or_none()
                    if device.status == 'offline':
                        self.adb_client.disconnect(serial)
                        adb_connect()
                        continue
                    if device.status != 'device':
                        continue
                else:
                    adb_connect()
                    continue
            except Exception as e:
                logger.warning(f'Error during adb_connect in watch loop: {e}')
                return False

            show_online(devices.first_or_none())

            try:
                pong = self.adb_shell(['echo', 'pong'])
            except Exception as e:
                logger.info(e)
                continue
            show_ping(pong)

            packages = self.list_app_packages(show_log=False)
            if not len(packages):
                continue
            show_package(packages)
            break

        if (
            self.config.script.device.emulator_window_minimize
            or self.config.script.device.run_background_only
        ):
            idx = self.emulator_instance.MuMuPlayer12_id or 0
            mumutool = self.emulator_instance.emulator.mumutool_path
            if os.path.isfile(mumutool):
                logger.info(f'Hiding macOS emulator window for instance {idx}')
                self._run_mumutool(mumutool, 'hide', str(idx))

        logger.info('Emulator start completed')
        return True

    def emulator_start(self) -> bool:
        logger.hr('Emulator start', level=1)
        for i in range(3):
            if i > 0 and not self._emulator_function_wrapper(self._emulator_stop):
                return False
            if self._emulator_function_wrapper(self._emulator_start):
                if self.emulator_start_watch():
                    return True
                logger.attr(2 - i, 'Failed to connect or start, try again')
                continue
            if not self._emulator_function_wrapper(self._emulator_stop):
                return False

        logger.error('Failed to start emulator 3 times, stopped')
        return False

    def emulator_stop(self) -> bool:
        logger.hr('Emulator stop', level=1)
        for _ in range(3):
            if self._emulator_function_wrapper(self._emulator_stop):
                return True
        logger.error('Failed to stop emulator 3 times, stopped')
        return False
