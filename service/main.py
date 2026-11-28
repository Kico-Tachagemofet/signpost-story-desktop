"""宿主进程入口（契约 5 §1.2 启动顺序、§7.1 开发态）。

发布态 / 主进程拉起：`python -X utf8 -m service.main`，stdin 第一行交 JSON 启动包：
  {"boot": 1, "host": "127.0.0.1", "port": 0, "token": "<64 hex>", "data_dir": "...",
   "packs_builtin_dir": "...", "scripts_dir": "...", "log_dir": "...", "renderer_origin": "app://grimoire",
   "secrets": {...}, "config": {...}}
  port 0 = 自选空闲端口。就绪后 stdout 打一行：READY {"port": 49321, "pid": 1234}
  绑定失败退出码 3；启动包读不出退出码 2。

开发态：命令行参数代替 stdin（给了 --data-dir 就走命令行）：
  python -X utf8 -m service.main --data-dir service/.devdata --port 0 [--token X] [--log-level INFO] [--renderer-origin app://grimoire]
  没给 --token 时自动生成一个，并附在 READY 行里（只有开发态这样，方便手工 curl）。

数据流：启动包 → Host(data_dir, token, …) → NarratorService(host)（适配器按启动包 config.providers / roles.beat 选，
缺省 claude_cli；换 /host/config 后下一拍生效）→ create_app(host) → uvicorn 绑定 127.0.0.1:<port> → READY。
`POST /host/shutdown` 让 uvicorn 退出，进程退出码 0。
"""
import argparse
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

EXIT_BOOT_INVALID = 2
EXIT_BIND_FAILED = 3


class _Redactor(logging.Filter):
    """日志抹除器：令牌与已加载密钥的值出现在任何日志行里都替换成 <redacted>（契约 5 §6.4）。"""

    def __init__(self, values):
        super().__init__()
        self.values = [v for v in values if v]

    def filter(self, record):
        if self.values:
            msg = record.getMessage()
            hit = False
            for v in self.values:
                if v in msg:
                    msg = msg.replace(v, "<redacted>")
                    hit = True
            if hit:
                record.msg = msg
                record.args = ()
        return True


def setup_logging(log_dir, level, redact_values):
    from service import config
    os.makedirs(log_dir, exist_ok=True)
    path = os.path.join(log_dir, time.strftime("engine-%Y%m%d.log"))
    root = logging.getLogger("service")
    root.setLevel(getattr(logging, str(level).upper(), logging.INFO))
    for h in list(root.handlers):
        root.removeHandler(h)
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(_Redactor(redact_values))
    root.addHandler(handler)
    root.propagate = False
    # 14 天滚动：删更早的日志文件
    cutoff = time.time() - config.LOG_RETENTION_DAYS * 86400
    for name in os.listdir(log_dir):
        if name.startswith("engine-") and name.endswith(".log"):
            full = os.path.join(log_dir, name)
            try:
                if os.path.getmtime(full) < cutoff:
                    os.remove(full)
            except OSError:
                pass
    return path


def read_boot_packet(argv):
    """返回 (boot: dict, dev_mode: bool)。"""
    from service import config
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--token", default=None)
    parser.add_argument("--log-level", default="INFO")
    parser.add_argument("--log-dir", default=None)
    parser.add_argument("--scripts-dir", default=None)
    parser.add_argument("--packs-dir", default=None)
    parser.add_argument("--renderer-origin", default=None)
    args = parser.parse_args(argv)
    if args.data_dir:
        boot = {"boot": 1, "host": "127.0.0.1", "port": args.port, "token": args.token or secrets.token_hex(32),
                "data_dir": args.data_dir, "packs_builtin_dir": args.packs_dir, "scripts_dir": args.scripts_dir,
                "log_dir": args.log_dir, "renderer_origin": args.renderer_origin or config.DEFAULT_RENDERER_ORIGIN,
                "secrets": {}, "config": {}, "log_level": args.log_level}
        return boot, True, args.token is None
    line = sys.stdin.readline()
    if not line.strip():
        raise ValueError("stdin 第一行没有启动包")
    boot = json.loads(line)
    if not isinstance(boot, dict) or boot.get("boot") != 1:
        raise ValueError("启动包格式不对（需要 boot: 1）")
    for key in ("token", "data_dir"):
        if not boot.get(key):
            raise ValueError(f"启动包缺 {key}")
    return boot, False, False


def _optional_narrator_retries(name):
    value = os.environ.get(name)
    if value is None:
        return None
    try:
        if not value.isascii() or not value.isdecimal():
            raise ValueError
        return int(value)
    except ValueError:
        raise ValueError(f"{name} 必须为非负整数（例如 0、1、2）") from None


def bind_socket(host, port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, int(port or 0)))
    sock.listen(128)
    sock.setblocking(False)
    return sock


def start_server(host_obj, *, port=0, bind_host="127.0.0.1", log_level="warning", in_thread=True):
    """绑定 → uvicorn.Server。in_thread=True 时在后台线程跑（测试 / 演示用），返回 (server, port, thread)。"""
    import uvicorn
    from service.app import create_app
    sock = bind_socket(bind_host, port)
    actual_port = sock.getsockname()[1]
    app = create_app(host_obj)
    cfg = uvicorn.Config(app, host=bind_host, port=actual_port, log_level=log_level, access_log=False,
                         log_config=None, lifespan="off")
    server = uvicorn.Server(cfg)

    def stop():
        server.should_exit = True
    app.state.stop_server = stop
    thread = None
    if in_thread:
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, name="service-uvicorn", daemon=True)
        thread.start()
        deadline = time.time() + 15
        while not server.started and time.time() < deadline:
            if not thread.is_alive():
                raise RuntimeError("uvicorn 线程提前退出")
            time.sleep(0.02)
        if not server.started:
            raise RuntimeError("uvicorn 15 秒内没有就绪")
        return server, actual_port, thread
    return server, actual_port, sock


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--internal-worker"]:
        # Frozen sys.executable is this application, not a Python CLI. Keep
        # registered pure workers ahead of Host/app imports and server startup.
        from service.internal_worker import main as worker_main
        return worker_main(argv[1:])
    try:
        boot, dev_mode, token_generated = read_boot_packet(argv)
        transport_retries = _optional_narrator_retries("DND_NARRATOR_TRANSPORT_RETRIES")
        repair_retries = _optional_narrator_retries("DND_NARRATOR_REPAIR_RETRIES")
    except Exception as exc:
        print(f"BOOT_INVALID {exc}", file=sys.stderr)
        return EXIT_BOOT_INVALID
    from service.host import Host
    from service.narrator import NarratorService
    from service.director import DirectorService
    from service.director_v2 import DirectorV2Service
    data_dir = os.path.abspath(boot["data_dir"])
    log_dir = boot.get("log_dir") or os.path.join(data_dir, "logs", "engine")
    secrets_table = boot.get("secrets") or {}
    log_path = setup_logging(log_dir, boot.get("log_level") or "INFO", [boot.get("token")] + list(secrets_table.values()))
    host_obj = Host(data_dir, boot["token"], scripts_dir=boot.get("scripts_dir"),
                    packs_builtin_dir=boot.get("packs_builtin_dir"), log_dir=log_dir,
                    renderer_origin=boot.get("renderer_origin"), secrets=secrets_table,
                    host_config=boot.get("config") or {})
    NarratorService(host_obj, transport_retries=transport_retries,
                    repair_retries=repair_retries)  # 叙述服务：按保存配置解析；保留显式 0/0 重试设置
    DirectorService(host_obj)                   # T-059：正式拍前导演入口，缺省 off
    DirectorV2Service(host_obj)                 # T-059：演员请求 / 探针的 director/2 生命周期
    want_port = int(boot.get("port") or 0)
    bind_host = boot.get("host") or "127.0.0.1"
    boot = None; secrets_table = None            # 启动包对象读完即丢，密钥只留在 Host 内存表（契约 5 §6.3）
    try:
        server, port, sock = start_server(host_obj, port=want_port, bind_host=bind_host, in_thread=False)
    except OSError as exc:
        print(f"BIND_FAILED {exc}", file=sys.stderr)
        return EXIT_BIND_FAILED
    ready = {"port": port, "pid": os.getpid()}
    if dev_mode and token_generated:
        ready["token"] = host_obj.token

    def announce():
        deadline = time.time() + 30
        while not server.started and time.time() < deadline:
            time.sleep(0.02)
        if server.started:
            sys.stdout.write("READY " + json.dumps(ready) + "\n")
            sys.stdout.flush()
            logging.getLogger("service").info("READY port=%s pid=%s log=%s", port, os.getpid(), log_path)
    threading.Thread(target=announce, name="service-ready", daemon=True).start()
    server.run(sockets=[sock])
    if not host_obj.shutting_down:
        host_obj.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
