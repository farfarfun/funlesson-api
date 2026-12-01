"""funlesson-api 命令行入口。

服务生命周期（`server run/start/stop/restart/status`），逻辑照搬 funflix。
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Annotated, Any, NoReturn

import typer

from funlesson_api import __version__

app = typer.Typer(help="funlesson-api 命令行工具")
server_app = typer.Typer(help="API 服务生命周期", no_args_is_help=True)
app.add_typer(server_app, name="server")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback(invoke_without_command=True)
def _main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="打印版本号后退出",
        ),
    ] = False,
) -> None:
    if ctx.invoked_subcommand is None:
        typer.echo(ctx.get_help())


# --- 输出 helpers ------------------------------------------------------------


def _fail(message: str) -> NoReturn:
    typer.secho(message, fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


def _ok(message: str) -> None:
    typer.secho(message, fg=typer.colors.GREEN)


def _warn(message: str) -> None:
    typer.secho(message, fg=typer.colors.YELLOW)


# --- server 子命令 ------------------------------------------------------------

DEFAULT_SERVER_HOST = "127.0.0.1"
DEFAULT_SERVER_PORT = 18812
PACKAGE_NAME = "funlesson-api"

SERVER_STOP_TIMEOUT_SECONDS = 10


def _default_server_config_path() -> Path:
    xdg_config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg_config_home) / "farfarfun" / "funlesson-api" / "config.toml"


def _server_state_dir() -> Path:
    return _default_server_config_path().parent


def _server_pid_file() -> Path:
    return _server_state_dir() / "server.pid"


def _server_log_file() -> Path:
    return _server_state_dir() / "server.log"


def _load_server_config(config: Path | None) -> dict[str, Any]:
    path = config or _default_server_config_path()
    if not path.exists():
        if config is not None:
            _fail(f"配置文件不存在：{path}")
        return {}

    suffix = path.suffix.lower()
    if suffix == ".toml":
        import tomllib

        data: dict[str, Any] = tomllib.loads(path.read_text(encoding="utf-8"))
    elif suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
    elif suffix == ".env":
        from dotenv import dotenv_values

        data = dict(dotenv_values(path))
    else:
        _fail(f"不支持的配置文件格式：{path.suffix}（仅支持 .toml / .json / .env）")
    return {str(key).lower(): value for key, value in data.items() if value is not None}


def _resolve_server_host_port(
    host: str | None, port: int | None, config: Path | None
) -> tuple[str, int]:
    file_config = _load_server_config(config)
    resolved_host = host or str(file_config.get("host") or DEFAULT_SERVER_HOST)
    resolved_port = (
        port
        if port is not None
        else int(file_config.get("port") or DEFAULT_SERVER_PORT)
    )
    return resolved_host, resolved_port


def _process_identity(pid: int) -> str | None:
    if sys.platform.startswith("linux"):
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            fields = stat.rsplit(") ", 1)[1].split()
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        except (OSError, IndexError):
            return None
        return None if fields[0] == "Z" else f"{boot}:{fields[19]}"
    try:
        info = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart=", "-o", "command="],
            capture_output=True,
            text=True,
            timeout=2,
            env={**os.environ, "LC_ALL": "C"},
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (info.stdout.strip() or None) if info.returncode == 0 else None


def _read_server_process() -> tuple[int, str] | None:
    try:
        record = json.loads(_server_pid_file().read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict):
        return None
    pid, identity = record.get("pid"), record.get("identity")
    if type(pid) is int and pid > 1 and identity and _process_identity(pid) == identity:
        return pid, identity
    return None


def _resolve_cli_executable() -> str:
    return shutil.which("funlesson-api") or sys.argv[0]


def _run_uv_tool(arguments: list[str]) -> None:
    result = subprocess.run(["uv", "tool", *arguments], check=False)
    if result.returncode != 0:
        _fail(f"uv tool 执行失败（退出码 {result.returncode}）")


@server_app.command("run")
def server_run(
    host: Annotated[str | None, typer.Option(help="监听地址，覆盖配置文件")] = None,
    port: Annotated[int | None, typer.Option(help="监听端口，覆盖配置文件")] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", help="配置文件路径（.toml/.json/.env），缺省用 XDG 默认路径"
        ),
    ] = None,
    reload: Annotated[
        bool, typer.Option(help="代码变更自动重载（开发用，不代表托管生命周期）")
    ] = False,
) -> None:
    """前台启动 API 服务，Ctrl-C 停止。

    调试、临时跑一下用这个；要后台常驻用 `funlesson-api server start`——它内部
    就是拉一个子进程跑这条命令，只是重定向了输出、写了 PID 文件。
    """
    import uvicorn

    resolved_host, resolved_port = _resolve_server_host_port(host, port, config)
    uvicorn.run(
        "funlesson_api.main:app",
        host=resolved_host,
        port=resolved_port,
        reload=reload,
    )


@server_app.command("start")
def server_start(
    host: Annotated[str | None, typer.Option(help="监听地址，覆盖配置文件")] = None,
    port: Annotated[int | None, typer.Option(help="监听端口，覆盖配置文件")] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", help="配置文件路径（.toml/.json/.env），缺省用 XDG 默认路径"
        ),
    ] = None,
) -> None:
    """后台启动 API 服务。

    拉一个子进程跑 `server run`，PID 写到配置目录下的 `server.pid`，输出
    重定向到同目录的 `server.log`。停止/重启见 `server stop` / `server restart`。
    """
    existing = _read_server_process()
    if existing is not None:
        _fail(f"funlesson-api 已在运行（pid {existing[0]}）")

    pid_file = _server_pid_file()
    log_file = _server_log_file()
    pid_file.parent.mkdir(parents=True, exist_ok=True)

    command = [_resolve_cli_executable(), "server", "run"]
    if host is not None:
        command += ["--host", host]
    if port is not None:
        command += ["--port", str(port)]
    if config is not None:
        command += ["--config", str(config)]

    with log_file.open("ab") as log:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    time.sleep(1)
    if process.poll() is not None:
        pid_file.unlink(missing_ok=True)
        _fail(f"funlesson-api 启动失败，看日志：{log_file}")

    identity = _process_identity(process.pid)
    if identity is None:
        process.terminate()
        _fail(f"无法确认 funlesson-api 进程身份，看日志：{log_file}")
    temp_file = pid_file.with_suffix(f".{process.pid}.tmp")
    temp_file.write_text(json.dumps({"pid": process.pid, "identity": identity}))
    temp_file.replace(pid_file)

    _, resolved_port = _resolve_server_host_port(host, port, config)
    _ok(
        f"funlesson-api 已启动（pid {process.pid}，端口 {resolved_port}，日志 {log_file}）"
    )


@server_app.command("stop")
def server_stop() -> None:
    """停止后台运行的 API 服务（发 SIGTERM，等它优雅退出）。"""
    pid_file = _server_pid_file()
    process = _read_server_process()
    if process is None:
        pid_file.unlink(missing_ok=True)
        _warn("funlesson-api 未在运行，或 PID 文件已失效")
        return
    pid, identity = process
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + SERVER_STOP_TIMEOUT_SECONDS
    while _process_identity(pid) == identity:
        if time.monotonic() >= deadline:
            _fail(
                f"funlesson-api 在 {SERVER_STOP_TIMEOUT_SECONDS}s 内未退出（pid {pid}）"
            )
        time.sleep(0.2)

    pid_file.unlink(missing_ok=True)
    _ok("funlesson-api 已停止")


@server_app.command("restart")
def server_restart(
    host: Annotated[str | None, typer.Option(help="监听地址，覆盖配置文件")] = None,
    port: Annotated[int | None, typer.Option(help="监听端口，覆盖配置文件")] = None,
    config: Annotated[
        Path | None,
        typer.Option(
            "--config", help="配置文件路径（.toml/.json/.env），缺省用 XDG 默认路径"
        ),
    ] = None,
) -> None:
    """重启：先 `stop`（没在跑也不报错），再 `start`。"""
    server_stop()
    server_start(host=host, port=port, config=config)


@server_app.command("status")
def server_status() -> None:
    """查看后台服务是否在跑，以及安装的版本号。"""
    process = _read_server_process()
    if process is not None:
        _ok(f"运行中（pid {process[0]}，版本 {__version__}）")
    elif _server_pid_file().exists():
        _warn(f"PID 文件失效（{_server_pid_file()}）")
    else:
        _warn("未在运行")


@app.command("upgrade")
def upgrade(
    version: Annotated[
        str | None, typer.Argument(help="目标版本，省略则升级到最新版")
    ] = None,
) -> None:
    """升级到最新版或指定版本。"""
    target = f"{PACKAGE_NAME}=={version}" if version else PACKAGE_NAME
    _run_uv_tool(["install", "--upgrade", target])


@app.command("rollback")
def rollback(version: Annotated[str, typer.Argument(help="要回退到的版本")]) -> None:
    """强制安装指定旧版本。"""
    _run_uv_tool(["install", "--force", f"{PACKAGE_NAME}=={version}"])


@app.command("uninstall")
def uninstall() -> None:
    """停止服务后卸载 funlesson-api。"""
    server_stop()
    _run_uv_tool(["uninstall", PACKAGE_NAME])


if __name__ == "__main__":
    app()
