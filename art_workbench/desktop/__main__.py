"""Run the native workbench. Suitable as the frozen Windows entry point."""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
from pathlib import Path
import sys
import tempfile

from art_workbench.__main__ import DEFAULT_PORT, port_arg
from art_workbench.installation import installation_root


def desktop_root():
    configured = os.getenv('ART_PLATFORM_DATA_ROOT')
    return Path(configured) if configured else installation_root() / 'workspace'


def main(argv=None):
    parser = argparse.ArgumentParser(description='2D 游戏美术工作台 · Windows 桌面端')
    parser.add_argument('--data-root', type=Path, default=desktop_root())
    parser.add_argument('--port', type=port_arg, default=DEFAULT_PORT)
    parser.add_argument('--diagnose', action='store_true', help='写入本地 Qt 和服务启动检查后退出')
    parser.add_argument('--diagnostic-output', type=Path, help=argparse.SUPPRESS)
    settings = parser.parse_args(argv)
    root = settings.data_root.expanduser().resolve()
    identity = hashlib.sha256(os.fsencode(root)).hexdigest()[:12]
    report = Path(tempfile.gettempdir()) / f'art-workbench-desktop-{identity}.log'
    logging.basicConfig(filename=report, encoding='utf-8', level=logging.WARNING)
    from PySide6.QtWidgets import QApplication
    from art_workbench.desktop.client import LocalService
    from art_workbench.desktop.window import Window
    app = QApplication([sys.argv[0]])
    app.setApplicationName('美术工作台')
    app.setOrganizationName('Local Art Workbench')
    service = LocalService(root, settings.port)
    if settings.diagnose:
        try:
            client = service.connect()
            response = client.read('/bootstrap')
            client.read('/projects?covers=1')
            from PySide6.QtCore import qVersion
            result = f'Qt {qVersion()} ({app.platformName()}) · {response["application"]} · API {response["schema_version"]}'
            if settings.diagnostic_output:
                settings.diagnostic_output.write_text(result + '\n', encoding='utf-8')
            elif sys.stdout:
                print(result)
        except Exception as exc:
            logging.exception('Desktop startup check failed')
            if settings.diagnostic_output:
                settings.diagnostic_output.write_text(f'工作台启动检查失败 · {exc}\n', encoding='utf-8')
            return 1
        finally:
            service.close()
        return 0
    try:
        window = Window(root, service)
        window.show()
        return app.exec()
    finally:
        service.close()


if __name__ == '__main__':
    raise SystemExit(main())
