"""AgenTest MCP stdio 客户端 — bugfix-agent 验证后端的设备通道。

职责边界（对齐 AgenTest 官方架构：「AI 是大脑，AgenTest 是手指」）：
本模块只做最小 MCP 通话（initialize → tools/call），不含任何测试智能；
步骤编排/判定仍在 verifier 子图（路由是代码，不交给模型）。

纪律对齐：
- 一切外部调用必须有界（timeout 必设）；超时/工具错误显性翻译为
  subprocess.TimeoutExpired / CalledProcessError，供 M2 自愈统一处理；
- 不落任何凭据；server stderr 只丢弃不记录。
"""
import atexit
import json
import os
import queue
import shutil
import subprocess
import threading

INIT_PARAMS = {
    "protocolVersion": "2024-11-05",
    "capabilities": {},
    "clientInfo": {"name": "bugfix-agent", "version": "0.1.0"},
}


class AgenTestError(RuntimeError):
    """agentest CLI 不可用等本地配置错误。"""


def resolved_cmd():
    """解析 agentest 可执行：AGENTEST_CMD 环境变量 > PATH 上的 agentest。

    不自动落 npx：运行期网络拉取会破坏流水线确定性；未安装即视为后端不可用
    （device_backend 自动回退 adb）。安装：npm install -g agentest。
    """
    cmd = os.environ.get("AGENTEST_CMD")
    if cmd:
        return cmd
    return shutil.which("agentest")


def available():
    """agentest CLI 可用性（快速探测：不启动进程、不做网络请求）。"""
    if os.environ.get("AGENTEST_DISABLE") == "1":
        return False
    return bool(resolved_cmd())


def allow_realdevice():
    """真机授权开关：AGENTEST_ALLOW_REALDEVICE=1 时真机可走 agentest 后端。

    只能由会话在用户**明确同意**后设置（须先告知：真机会被自动安装 2 个
    helper APK——helper + instrumentation test，以 shell UID 运行）。
    未设置=模拟器专属（默认红线，device_backend 强制校验）。
    """
    return os.environ.get("AGENTEST_ALLOW_REALDEVICE", "").strip() == "1"


def content_text(content):
    """MCP content 数组 → 拼接文本（只取 type=text 项）。"""
    if isinstance(content, str):
        return content
    parts = []
    for c in content or []:
        if isinstance(c, dict) and c.get("type") == "text":
            parts.append(str(c.get("text") or ""))
    return "\n".join(parts)


class AgenTestClient:
    """单进程复用的 MCP stdio 客户端（行分隔 JSON-RPC 2.0）。"""

    def __init__(self, cmd=None):
        self._cmd = cmd or resolved_cmd()
        self._proc = None
        self._lock = threading.Lock()
        self._next_id = 0
        self._pending = {}                     # id -> Queue(1)

    # ---- 进程与握手 ----

    def _ensure(self):
        if self._proc is not None and self._proc.poll() is None:
            return
        if not self._cmd:
            raise AgenTestError("agentest CLI 不可用（先 npm install -g agentest）")
        argv = self._cmd if isinstance(self._cmd, list) else self._cmd.split()
        self._proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1)
        threading.Thread(target=self._read_loop, daemon=True).start()
        self._rpc("initialize", INIT_PARAMS, 30)
        self._notify("notifications/initialized")

    def _read_loop(self):
        proc = self._proc
        assert proc is not None and proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue                       # 非 JSON 噪声行：丢弃，读线程不炸
            if not isinstance(msg, dict) or msg.get("id") is None:
                continue                       # server 通知/进度：与请求-响应无关
            q = self._pending.get(msg["id"])
            if q is not None:
                q.put(msg)

    # ---- 协议原语 ----

    def _write(self, obj):
        proc = self._proc
        assert proc is not None and proc.stdin is not None
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def _notify(self, method):
        self._write({"jsonrpc": "2.0", "method": method})

    def _rpc(self, method, params, timeout):
        self._ensure()
        with self._lock:
            self._next_id += 1
            i = self._next_id
        q = queue.Queue(maxsize=1)
        self._pending[i] = q
        try:
            self._write({"jsonrpc": "2.0", "id": i,
                         "method": method, "params": params})
            msg = q.get(timeout=timeout)
        except queue.Empty:
            raise subprocess.TimeoutExpired(cmd=f"agentest:{method}",
                                            timeout=timeout)
        except OSError as e:                   # 管道断：server 进程死亡，显性失败
            raise subprocess.CalledProcessError(1, f"agentest:{method}",
                                                stderr=str(e))
        finally:
            self._pending.pop(i, None)
        if isinstance(msg, dict) and msg.get("error"):
            err = msg["error"]
            raise subprocess.CalledProcessError(
                1, f"agentest:{method}",
                stderr=json.dumps(err, ensure_ascii=False)[:400])
        return (msg or {}).get("result") or {}

    # ---- 对外 API ----

    def call_tool(self, name, args=None, timeout=60):
        """调用 MCP 工具；isError/超时/管道断 → subprocess 异常（M2 自愈可接管）。"""
        res = self._rpc("tools/call", {"name": name, "arguments": args or {}},
                        timeout)
        if res.get("isError"):
            raise subprocess.CalledProcessError(
                1, f"agentest:{name}",
                stderr=content_text(res.get("content"))[:400])
        return res.get("content") or []

    def close(self):
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass                               # 收尾尽力而为：进程将被 terminate
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass                           # 已退出/已死：无需再处理


_CLIENT = None


def client():
    """进程级单例；atexit 兜底回收，避免孤儿 npx/server 进程。"""
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = AgenTestClient()
        atexit.register(_CLIENT.close)
    return _CLIENT
