import json
import os
import re
import typing as t

import psutil

from module.device.platform2.emulator_base import (
    EmulatorBase,
    EmulatorInstanceBase,
    EmulatorManagerBase,
    remove_duplicated_path,
)
from module.device.platform2.utils import cached_property

DEFAULT_MUMU_MAC_VMS_DIR = os.path.expanduser(
    '~/Library/Application Support/com.netease.mumu.nemux/vms'
)

MUMU_MAC_APP_NAMES = (
    'MuMuPlayer.app',
    'MuMu模拟器Pro.app',
    'MuMuPlayer Pro.app',
)


def normalize_app_path(path: str) -> str:
    """
    Normalize any path inside a macOS .app bundle to the outermost .app root.
    E.g.
        "/Applications/MuMuPlayer.app/Contents/MacOS/MuMuPlayer"
        -> "/Applications/MuMuPlayer.app"
    """
    if not path:
        return ''
    normalized = os.path.abspath(path).replace('\\', '/')
    match = re.match(r'^(.*?/[^/]+\.app)(?:/|$)', normalized)
    if match:
        return match.group(1)
    return normalized


class EmulatorInstance(EmulatorInstanceBase):
    @cached_property
    def emulator(self):
        """
        Returns:
            Emulator:
        """
        return Emulator(self.path)


class Emulator(EmulatorBase):
    def __init__(self, path: str, vms_dir: t.Optional[str] = None):
        normalized = normalize_app_path(path)
        super().__init__(normalized)
        self.vms_dir = vms_dir or DEFAULT_MUMU_MAC_VMS_DIR

    @classmethod
    def path_to_type(cls, path: str) -> str:
        """
        Args:
            path: Path to macOS .app bundle or inner executable.

        Returns:
            str: Emulator type, or '' if not a supported macOS emulator.
        """
        app_path = normalize_app_path(path)
        base = os.path.basename(app_path).lower()
        if base in {name.lower() for name in MUMU_MAC_APP_NAMES}:
            return cls.MuMuPlayerMac
        if base.endswith('.app') and 'mumu' in base and 'emulator.app' not in base:
            return cls.MuMuPlayerMac
        return ''

    @property
    def mumutool_path(self) -> str:
        candidates = [
            os.path.join(self.path, 'Contents/MacOS/mumutool'),
            os.path.join(self.path, 'Contents/MacOS/mumu-cli'),
        ]
        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate
        return candidates[0]

    def iter_instances(self) -> t.Iterable[EmulatorInstance]:
        """
        Enumerate MuMuPlayer Mac instances from com.netease.mumu.nemux/vms/<id>/setting/vm.json.
        """
        if self != Emulator.MuMuPlayerMac:
            return

        yielded = False
        if os.path.isdir(self.vms_dir):
            try:
                entries = sorted(
                    (e for e in os.listdir(self.vms_dir) if re.match(r'^\d+$', e)),
                    key=lambda x: int(x),
                )
            except OSError:
                entries = []

            for entry in entries:
                entry_dir = os.path.join(self.vms_dir, entry)
                if not os.path.isdir(entry_dir):
                    continue
                idx = int(entry)
                port = 16384 + 32 * idx
                vm_json = os.path.join(entry_dir, 'setting', 'vm.json')
                if os.path.isfile(vm_json):
                    try:
                        with open(vm_json, 'r', encoding='utf-8') as f:
                            data = json.load(f)
                        custom_port = int(data.get('customAdbPort') or 0)
                        adb_port = int(data.get('adbPort') or 0)
                        if custom_port > 0:
                            port = custom_port
                        elif adb_port > 0:
                            port = adb_port
                    except (OSError, ValueError, TypeError):
                        pass

                yielded = True
                yield EmulatorInstance(
                    serial=f'127.0.0.1:{port}',
                    name=f'MuMuPlayerMac-{idx}',
                    path=self.path,
                )

        if not yielded and os.path.exists(self.path):
            yield EmulatorInstance(
                serial='127.0.0.1:16384',
                name='MuMuPlayerMac-0',
                path=self.path,
            )

    def iter_adb_binaries(self) -> t.Iterable[str]:
        """
        Yields:
            str: Filepath to adb binaries bundled inside MuMuPlayer.app.
        """
        if self != Emulator.MuMuPlayerMac:
            return

        candidates = [
            os.path.join(
                self.path,
                'Contents/MacOS/MuMuEmulator.app/Contents/MacOS/tools/adb',
            ),
            os.path.join(self.path, 'Contents/MacOS/tools/adb'),
            os.path.join(self.path, 'Contents/Resources/adb'),
        ]
        for exe in candidates:
            if os.path.isfile(exe):
                yield exe


class EmulatorManager(EmulatorManagerBase):
    def __init__(
        self,
        *args,
        vms_dir: t.Optional[str] = None,
        app_dirs: t.Optional[t.Sequence[str]] = None,
        **kwargs,
    ):
        self._vms_dir = vms_dir
        self._app_dirs = list(app_dirs) if app_dirs is not None else [
            '/Applications',
            os.path.expanduser('~/Applications'),
        ]
        super().__init__(*args, **kwargs)

    @staticmethod
    def iter_running_emulator() -> t.Iterable[str]:
        """
        Yields:
            str: Path to running macOS emulator .app bundles.
        """
        for proc in psutil.process_iter():
            try:
                exe = proc.exe()
            except (psutil.AccessDenied, psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
                continue
            if not exe:
                continue
            app_path = normalize_app_path(exe)
            if Emulator.is_emulator(app_path):
                yield app_path

    @cached_property
    def all_emulators(self) -> t.List[Emulator]:
        candidates = []
        for folder in self._app_dirs:
            if not os.path.isdir(folder):
                continue
            for app_name in MUMU_MAC_APP_NAMES:
                app_path = os.path.join(folder, app_name)
                if os.path.exists(app_path):
                    candidates.append(normalize_app_path(app_path))

        for running in self.iter_running_emulator():
            if os.path.exists(running):
                candidates.append(running)

        emulators = []
        for path in remove_duplicated_path(candidates):
            if Emulator.is_emulator(path):
                emulators.append(Emulator(path, vms_dir=self._vms_dir))
        return emulators

    @cached_property
    def all_emulator_instances(self) -> t.List[EmulatorInstance]:
        instances = []
        for emulator in self.all_emulators:
            instances += list(emulator.iter_instances())
        return instances
