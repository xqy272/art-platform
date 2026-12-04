"""Entry point for the standalone application."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import logging
import os
from pathlib import Path
import sys
from urllib.request import ProxyHandler, build_opener
import webbrowser

from . import APPLICATION
from .cli import add_cli_parser
from .errors import WorkbenchError
from .server import ArtHTTPServer, HOST
from .service import ArtService, LocalWorker
from .workspace import Workspace, hold_workspace, prepare_root, sha
from .agent_runtime import AgentRuntime
from .production import ProductionWorker

DEFAULT_PORT = 8877


def default_root() -> Path:
    if configured := os.getenv("ART_PLATFORM_DATA_ROOT"):
        return Path(configured)
    return Path(__file__).resolve().parent.parent / "workspace"


def same_instance(url, root) -> bool:
    try:
        opener = build_opener(ProxyHandler({}))
        with opener.open(url + "/api/health", timeout=0.5) as response:
            health = json.loads(response.read(4096))
        return (
            isinstance(health, dict) and health.get("application") == APPLICATION
            and health.get("data_identity") == sha(os.path.normcase(str(root)).encode("utf-8"))
        )
    except (OSError, ValueError):
        return False


@contextmanager
def service_session(root, port):
    root = prepare_root(root)
    with hold_workspace(root):
        service = ArtService(Workspace(root))
        from .connections import Connections
        Connections(service.workspace).retire_imported_request_limits()
        from .naming import repair_generated_names
        repair_generated_names(service.workspace)
        worker = LocalWorker(service)
        agent = AgentRuntime(service)
        with ArtHTTPServer(port, service, worker) as server, worker, agent, ProductionWorker(service):
            server.agent = agent
            yield server


def serve(args):
    root = args.data_root.expanduser().resolve()
    url = f"http://{HOST}:{args.port}"
    if args.open and args.port and same_instance(url, root):
        webbrowser.open(url)
        return
    with service_session(root, args.port) as server:
        print(server.url, flush=True)
        if args.open:
            webbrowser.open(server.url)
        server.serve_forever(poll_interval=0.25)


def port_arg(value):
    port = int(value)
    if not 0 <= port <= 65535:
        raise argparse.ArgumentTypeError("端口需要在 0 到 65535 之间。")
    return port


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m art_workbench", description="独立的本地 2D 美术工作台")
    operations = parser.add_subparsers(dest="operation", required=True)
    server = operations.add_parser("serve", help="启动工作台服务")
    server.add_argument("--data-root", type=Path, default=default_root())
    server.add_argument("--port", type=port_arg, default=DEFAULT_PORT)
    server.add_argument(
        "--open", action=argparse.BooleanOptionalAction, default=False,
        help="打开浏览器；同一端口和数据目录的实例可复用",
    )
    server.set_defaults(run=serve)
    add_cli_parser(operations, DEFAULT_PORT, port_arg)
    mcp = operations.add_parser("mcp", help="通过 stdio 给外部 Agent 提供同一制作服务")
    mcp.add_argument("--port", type=port_arg, default=DEFAULT_PORT)
    mcp.set_defaults(run=lambda options: __import__("art_workbench.mcp_server", fromlist=["run_stdio"]).run_stdio(options.port))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    try:
        return args.run(args) or 0
    except KeyboardInterrupt:
        return 0
    except WorkbenchError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"无法打开数据目录或端口：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
