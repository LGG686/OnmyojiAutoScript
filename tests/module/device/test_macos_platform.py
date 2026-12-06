import json
from types import SimpleNamespace

import pytest

from module.device.connection import Connection
from module.device.platform2.emulator_mac import (
    Emulator,
    EmulatorInstance,
    EmulatorManager,
    normalize_app_path,
)
from module.device.platform2.platform_base import serial_to_id
from module.exception import EmulatorNotRunningError


def test_normalize_app_path_resolves_outermost_app_bundle():
    nested = (
        '/Applications/MuMuPlayer.app/Contents/MacOS/'
        'MuMuEmulator.app/Contents/MacOS/MuMuEmulator'
    )
    assert normalize_app_path(nested) == '/Applications/MuMuPlayer.app'
    assert Emulator.path_to_type(nested) == Emulator.MuMuPlayerMac
    assert Emulator.is_emulator('/Applications/MuMuPlayer.app') is True
    assert Emulator.is_emulator('/Applications/Safari.app') is False


def test_emulator_mac_parses_symlinked_vms_and_bundled_adb(tmp_path, monkeypatch):
    monkeypatch.setattr(EmulatorManager, 'iter_running_emulator', staticmethod(lambda: []))

    apps_dir = tmp_path / 'Applications'
    app_bundle = apps_dir / 'MuMuPlayer.app'
    adb_file = (
        app_bundle
        / 'Contents/MacOS/MuMuEmulator.app/Contents/MacOS/tools/adb'
    )
    mumutool_file = app_bundle / 'Contents/MacOS/mumutool'
    adb_file.parent.mkdir(parents=True)
    adb_file.write_text('#!/bin/sh\n', encoding='utf-8')
    mumutool_file.write_text('#!/bin/sh\n', encoding='utf-8')

    bundles_dir = tmp_path / 'bundles'
    vm0_bundle = bundles_dir / 'mumu_0.mad'
    (vm0_bundle / 'setting').mkdir(parents=True)
    (vm0_bundle / 'setting' / 'vm.json').write_text(
        json.dumps({'adbPort': 16384, 'customAdbPort': 0}),
        encoding='utf-8',
    )

    vm1_bundle = bundles_dir / 'mumu_1.mad'
    (vm1_bundle / 'setting').mkdir(parents=True)
    (vm1_bundle / 'setting' / 'vm.json').write_text(
        json.dumps({'adbPort': 16416, 'customAdbPort': 16500}),
        encoding='utf-8',
    )

    vms_dir = tmp_path / 'vms'
    vms_dir.mkdir()
    (vms_dir / '0').symlink_to(vm0_bundle, target_is_directory=True)
    (vms_dir / '1').symlink_to(vm1_bundle, target_is_directory=True)

    manager = EmulatorManager(vms_dir=str(vms_dir), app_dirs=[str(apps_dir)])
    instances = manager.all_emulator_instances

    assert len(instances) == 2
    assert instances[0].serial == '127.0.0.1:16384'
    assert instances[0].name == 'MuMuPlayerMac-0'
    assert instances[0].MuMuPlayer12_id == 0
    assert instances[0].MuMuPlayer12_id == serial_to_id('127.0.0.1:16384')
    assert instances[0] == Emulator.MuMuPlayerMac
    assert instances[0] == Emulator.MuMuPlayerFamily

    assert instances[1].serial == '127.0.0.1:16500'
    assert instances[1].name == 'MuMuPlayerMac-1'
    assert instances[1].MuMuPlayer12_id == 1

    assert manager.all_adb_binaries == [str(adb_file)]
    assert manager.all_emulators[0].mumutool_path == str(mumutool_file)


def test_emulator_mac_falls_back_to_default_instance_before_first_launch(tmp_path):
    app_bundle = tmp_path / 'MuMuPlayer.app'
    app_bundle.mkdir()
    emu = Emulator(str(app_bundle), vms_dir=str(tmp_path / 'missing_vms'))

    instances = list(emu.iter_instances())
    assert len(instances) == 1
    assert instances[0] == EmulatorInstance(
        serial='127.0.0.1:16384',
        name='MuMuPlayerMac-0',
        path=str(app_bundle),
    )


def test_adb_connect_raises_emulator_not_running_on_posix_connection_refused():
    conn = object.__new__(Connection)
    conn.config = SimpleNamespace(DEVICE_OVER_HTTP=False)
    conn.list_device = lambda: []
    conn.adb_client = SimpleNamespace(
        connect=lambda serial: f"failed to connect to '{serial}': Connection refused"
    )

    with pytest.raises(EmulatorNotRunningError):
        Connection.adb_connect(conn, '127.0.0.1:16384')


def test_benchmark_excludes_windows_only_methods_on_non_windows(monkeypatch):
    import module.daemon.benchmark as bench_mod

    monkeypatch.setattr(bench_mod, 'IS_WINDOWS', False)
    bench = object.__new__(bench_mod.Benchmark)
    bench.config = SimpleNamespace(
        Benchmark_DeviceType='emulator_android_12',
        script=SimpleNamespace(device=SimpleNamespace(handle='MuMuPlayer')),
    )
    bench.device = SimpleNamespace(sdk_ver=31, is_chinac_phone_cloud=False)

    screenshots, clicks = bench.get_test_methods()
    assert 'window_background' not in screenshots
    assert 'nemu_ipc' not in screenshots
    assert 'window_message' not in clicks

    captured = {}

    def fake_benchmark(screenshot_tuple, click_tuple):
        captured['screenshots'] = screenshot_tuple
        return 'DroidCast_raw', 'uiautomator2'

    bench.benchmark = fake_benchmark
    fastest = bench.run_simple_screenshot_benchmark()
    assert fastest == 'DroidCast_raw'
    assert 'window_background' not in captured['screenshots']
    assert 'nemu_ipc' not in captured['screenshots']


def test_core_modules_and_daily_trifles_import_without_win32():
    import module.device.device as device_mod
    import module.server.app as app_mod
    import script as script_mod
    import tasks.DailyTrifles.script_task as daily_trifles_mod

    assert hasattr(device_mod, 'Device')
    assert hasattr(app_mod, 'fastapi_app')
    assert hasattr(script_mod, 'Script')
    assert hasattr(daily_trifles_mod, 'ScriptTask')

    dummy_dev = object.__new__(device_mod.Device)
    dummy_dev.config = SimpleNamespace(
        script=SimpleNamespace(desktop=SimpleNamespace(enable=False))
    )
    assert dummy_dev.app_lost_login() is False
    assert dummy_dev.desktop_window_exists() is False

    import numpy as np
    from tasks.Restart.assets import RestartAssets

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(device_mod, 'IS_MACINTOSH', True)
    monkeypatch.setattr(RestartAssets.I_LOGIN_8, 'match', lambda img: True)
    dummy_dev.image = np.zeros((720, 1280, 3), dtype=np.uint8)
    assert dummy_dev.app_lost_login() is True
    monkeypatch.undo()


def test_macos_auto_serial_deduplicates_emulator_5554_and_16384(monkeypatch):
    import module.device.connection as conn_mod
    from module.map.map_grids import SelectedGrids

    monkeypatch.setattr(conn_mod, 'IS_MACINTOSH', True)
    conn = object.__new__(Connection)
    conn.serial = 'auto'
    conn.config = SimpleNamespace(
        script=SimpleNamespace(device=SimpleNamespace(serial='auto'))
    )
    conn.all_emulator_instances = [
        EmulatorInstance(
            serial='127.0.0.1:16384',
            name='MuMuPlayerMac-0',
            path='/Applications/MuMuPlayer.app',
        )
    ]
    conn.list_device = lambda: SelectedGrids([
        SimpleNamespace(serial='127.0.0.1:16384', status='device'),
        SimpleNamespace(serial='emulator-5554', status='device'),
    ])

    Connection.detect_device(conn)
    assert conn.serial == '127.0.0.1:16384'


def test_macos_nemux_vertical_framebuffer_and_package_enum(monkeypatch):
    import module.device.connection as conn_mod
    from module.config.server import VALID_PACKAGE, to_server
    from tasks.Script.config_device import PackageName

    assert PackageName.NETEASE_MUMU_MAC.value == 'com.netease.onmyoji.mumumnqmacos_cps'
    assert VALID_PACKAGE['com.netease.onmyoji.mumumnqmacos_cps'] == 'cn'
    assert to_server('com.netease.onmyoji.mumumnqmacos_cps') == 'cn'

    monkeypatch.setattr(conn_mod, 'IS_MACINTOSH', True)
    conn = object.__new__(Connection)
    conn.nemud_app_keep_alive = ''
    conn.adb_getprop = lambda prop: 'true' if prop == 'ro.build.version.nemux' else ''
    assert Connection.is_mumu_over_version_356.func(conn) is True


def test_platform_mac_auto_serial_with_saved_name_and_42004_fallback(tmp_path, monkeypatch):
    from module.device.platform2.platform_mac import PlatformMac

    app_bundle = tmp_path / 'MuMuPlayer.app'
    mumutool = app_bundle / 'Contents/MacOS/mumutool'
    mumutool.parent.mkdir(parents=True)
    mumutool.write_text('#!/bin/sh\n', encoding='utf-8')

    inst0 = EmulatorInstance(serial='127.0.0.1:16384', name='MuMuPlayerMac-0', path=str(app_bundle))
    inst1 = EmulatorInstance(serial='127.0.0.1:16416', name='MuMuPlayerMac-1', path=str(app_bundle))

    plat = object.__new__(PlatformMac)
    plat.all_emulator_instances = [inst1, inst0]
    plat.config = SimpleNamespace(
        script=SimpleNamespace(
            device=SimpleNamespace(emulator_window_minimize=False, run_background_only=False)
        )
    )

    assert plat.find_emulator_instance(serial='auto', name='MuMuPlayerMac-1') == inst1
    assert plat.find_emulator_instance(serial='auto', name='') == inst0

    fallback_calls = []
    monkeypatch.setattr(PlatformMac, '_is_app_running', staticmethod(lambda _: True))
    monkeypatch.setattr(PlatformMac, '_is_emulator_vm_running', classmethod(lambda cls, idx: len(fallback_calls) > 0))
    monkeypatch.setattr(
        PlatformMac,
        '_run_mumutool',
        staticmethod(lambda *args, **kwargs: (0, '{"errcode": 42004, "message": "RemoteWebServerError.invalidUser"}')),
    )
    monkeypatch.setattr(
        PlatformMac,
        '_start_vm_via_applescript',
        classmethod(lambda cls, path, idx: fallback_calls.append((path, idx)) or True),
    )

    plat._emulator_start(inst0)
    assert fallback_calls == [(str(app_bundle), 0)]


def test_macos_multi_instance_auto_serial_selection(monkeypatch):
    import module.device.connection as conn_mod
    from module.map.map_grids import SelectedGrids

    monkeypatch.setattr(conn_mod, 'IS_MACINTOSH', True)
    inst0 = EmulatorInstance(serial='127.0.0.1:16384', name='MuMuPlayerMac-0', path='/Applications/MuMuPlayer.app')
    inst1 = EmulatorInstance(serial='127.0.0.1:16385', name='MuMuPlayerMac-1', path='/Applications/MuMuPlayer.app')

    # 1) Multiple instances configured, adb not connected yet, saved emulatorinfo_name binds exact instance
    conn = object.__new__(Connection)
    conn.serial = 'auto'
    conn.config = SimpleNamespace(
        script=SimpleNamespace(device=SimpleNamespace(serial='auto', emulatorinfo_name='MuMuPlayerMac-0'))
    )
    conn.all_emulator_instances = [inst0, inst1]
    conn.list_device = lambda: SelectedGrids([])
    Connection.detect_device(conn)
    assert conn.serial == '127.0.0.1:16384'

    # 2) New config without saved name picks the single currently running MuMu VM
    conn2 = object.__new__(Connection)
    conn2.serial = 'auto'
    conn2.config = SimpleNamespace(
        script=SimpleNamespace(device=SimpleNamespace(serial='auto', emulatorinfo_name=''))
    )
    conn2.all_emulator_instances = [inst0, inst1]
    conn2._is_emulator_vm_running = lambda idx: idx == 1
    conn2.list_device = lambda: SelectedGrids([])
    Connection.detect_device(conn2)
    assert conn2.serial == '127.0.0.1:16385'


def test_auto_checkin_biggod_adb_and_arm64_frida_resolution(tmp_path, monkeypatch):
    import tasks.AutoCheckinBigGod.script_task as bg_mod

    fake_adb = tmp_path / 'adb'
    fake_adb.write_text('#!/bin/sh\n', encoding='utf-8')

    monkeypatch.setattr(bg_mod.sys, 'platform', 'darwin')
    task = object.__new__(bg_mod.ScriptTask)
    task.device = SimpleNamespace(adb_binary=str(fake_adb), serial='127.0.0.1:16384')
    task._adb_shell = lambda cmd, timeout=15: 'arm64-v8a' if 'ro.product.cpu.abi' in cmd else ''
    task._get_frida_version = lambda: '17.6.2'

    assert task._get_adb_exe() == str(fake_adb)
    arch, ver, local_bin, local_xz = task._resolve_frida_local_paths()
    assert arch == 'arm64'
    assert ver == '17.6.2'
    assert local_bin.endswith('frida-server-17.6.2-android-arm64')
    assert local_xz.endswith('frida-server-17.6.2-android-arm64.xz')




