"""Phase 2 实操执行器：将经校验的钉钉回填计划执行到 Chrome（支持 --dry-run 与 live --apply）。

安全约束：
- 仅接受 validation.ok == True 的计划；拒绝任何跳过校验的裸操作；
- 默认 dry-run 只打印执行脚本与步骤，不操作浏览器；
- live --apply 模式：先核对目标文档 node id 与当前选中 Tab；贴图前清空目标格旧图；
  完成后等待「已保存」并刷新页面，导出 canvas[1] 回读截图供人工/Judge 复核。
"""
from __future__ import annotations

import base64
import json
import shlex
import subprocess
import time
from pathlib import Path
from typing import Any


def build_applescript_commands(plan: dict[str, Any], *, verify_png: Path) -> list[str]:
    """为单个已校验计划生成分步说明（供审计与 dry-run 预览）。"""
    if not plan.get("validation", {}).get("ok"):
        errs = plan.get("validation", {}).get("errors") or ["validation failed"]
        raise ValueError(f"Refusing invalid sheet plan: {errs}")
    steps: list[str] = [
        f"focus Chrome tab containing node_id={plan['doc_node_id']}",
        f"switch to sheet tab '{plan['sheet_name']}'",
    ]
    for op in plan.get("ops", []):
        if op["kind"] == "image":
            steps.append(
                f"select {op['cell']} -> clear_before_paste={op['clear_before_paste']} -> paste image {op['value']}"
            )
        else:
            steps.append(f"select {op['cell']} -> paste text ({len(op['value'])} chars)")
    steps.append("wait for '已保存' badge -> reload page -> confirm sheet tab")
    steps.append(f"export canvas[1] verification screenshot -> {verify_png}")
    return steps


def _run_osascript(script: str) -> str:
    r = subprocess.run(
        ["osascript", "-"],
        input=script.encode("utf-8"),
        capture_output=True,
        timeout=30,
        check=True,
    )
    return r.stdout.decode("utf-8", errors="replace").strip()


def _js_exec_applescript(node_id: str, js: str) -> str:
    return (
        'tell application "Google Chrome"\n'
        f'set docTab to first tab of front window whose URL contains {json.dumps(node_id)}\n'
        f'execute docTab javascript {json.dumps(js)}\n'
        'end tell\n'
    )


def _js_select_cell(node_id: str, sheet_name: str, cell: str) -> str:
    js = (
        "(()=>{const f=document.querySelector('#wiki-new-sheet-iframe');"
        "if(!f||!f.contentDocument)return 'NO_IFRAME';"
        "const d=f.contentDocument;const w=d.defaultView;"
        f"if(d.querySelector('[id^=sheet-tab].selected')?.innerText.trim()!=={json.dumps(sheet_name)})return 'WRONG_TAB';"
        "d.querySelector('[data-testid=SelectionDisplayContainer]')?.click();"
        "const i=d.activeElement;"
        "if(i&&i.tagName==='INPUT'){"
        f"Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype,'value').set.call(i,{json.dumps(cell)});"
        "i.dispatchEvent(new w.Event('input',{bubbles:true}));"
        "for(const t of ['keydown','keypress','keyup'])"
        "i.dispatchEvent(new w.KeyboardEvent(t,{key:'Enter',code:'Enter',keyCode:13,which:13,bubbles:true}));"
        "}return 'OK';})()"
    )
    return _js_exec_applescript(node_id, js)


def _read_canvas_snapshot(node_id: str) -> dict[str, Any]:
    verify_js = (
        "(()=>{const f=document.querySelector('#wiki-new-sheet-iframe');"
        "if(!f||!f.contentDocument)return JSON.stringify({error:'NO_IFRAME',saved:false,png:''});"
        "const d=f.contentDocument;"
        "const saved=d.body.innerText.includes('已保存');"
        "const cv=d.querySelectorAll('canvas')[1];"
        "return JSON.stringify({saved,png:cv?cv.toDataURL('image/png').split(',')[1]:''});})()"
    )
    raw = _run_osascript(_js_exec_applescript(node_id, verify_js))
    if not raw:
        return {"saved": False, "png": "", "error": "empty_osascript_response"}
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        return {"saved": False, "png": "", "error": f"invalid_json: {exc}"}


def apply_sheet_plan(
    plan: dict[str, Any],
    *,
    verify_png: Path,
    dry_run: bool = True,
    save_timeout_s: float = 12.0,
) -> dict[str, Any]:
    """执行（或 dry-run 预览）钉钉回填计划。"""
    steps = build_applescript_commands(plan, verify_png=verify_png)
    if dry_run:
        return {
            "mode": "dry-run",
            "ok": True,
            "step_count": len(steps),
            "steps": steps,
            "verify_png": str(verify_png),
        }

    node_id = plan["doc_node_id"]
    sheet_name = plan["sheet_name"]
    executed: list[str] = []
    has_image_op = any(op["kind"] == "image" for op in plan.get("ops", []))
    before_snap = _read_canvas_snapshot(node_id) if has_image_op else {"png": ""}

    for op in plan.get("ops", []):
        cell = op["cell"]
        sel_res = _run_osascript(_js_select_cell(node_id, sheet_name, cell))
        if sel_res != "OK":
            raise RuntimeError(f"Failed selecting {cell}: {sel_res}")

        if op["kind"] == "image":
            # 清旧图：发送 Delete 清理单元格内容，防双图并排
            if op.get("clear_before_paste"):
                clr_js = (
                    "(()=>{const d=document.querySelector('#wiki-new-sheet-iframe').contentDocument;"
                    "const w=d.defaultView;"
                    "d.activeElement?.dispatchEvent(new w.KeyboardEvent('keydown',{key:'Delete',code:'Delete',keyCode:46,which:46,bubbles:true}));"
                    "return 'CLEARED';})()"
                )
                _run_osascript(_js_exec_applescript(node_id, clr_js))
            p = Path(op["value"])
            paste_js = (
                "(()=>{const d=document.querySelector('#wiki-new-sheet-iframe').contentDocument;"
                "const w=d.defaultView;"
                f"if(d.querySelector('[data-testid=SelectionDisplayContainer]')?.innerText!=={json.dumps(cell)})return 'WRONG_CELL';"
                "const dt=new w.DataTransfer();"
                f"dt.items.add(new w.File([Uint8Array.from(atob('__B64__'),c=>c.charCodeAt(0))],{json.dumps(p.name)},{{type:'image/png'}}));"
                "return String(d.activeElement.dispatchEvent(new w.ClipboardEvent('paste',{bubbles:true,cancelable:true,clipboardData:dt})));})()"
            )
            paste_expr = json.dumps(paste_js).replace("__B64__", '" & dat & "')
            shell_cmd = f"base64 -i {shlex.quote(str(p))}"
            script = (
                f"set dat to do shell script {json.dumps(shell_cmd)}\n"
                'tell application "Google Chrome"\n'
                f'set docTab to first tab of front window whose URL contains {json.dumps(node_id)}\n'
                f'execute docTab javascript ({paste_expr})\n'
                'end tell\n'
            )
            res = _run_osascript(script)
            if res != "true":
                return {
                    "mode": "apply",
                    "ok": False,
                    "error": f"image paste failed at {cell}: {res}",
                    "executed": executed,
                    "verify_png": "",
                }
            executed.append(f"image:{cell}:{res}")
        else:
            txt_js = (
                "(()=>{const d=document.querySelector('#wiki-new-sheet-iframe').contentDocument;"
                "const w=d.defaultView;"
                f"if(d.querySelector('[data-testid=SelectionDisplayContainer]')?.innerText!=={json.dumps(cell)})return 'WRONG_CELL';"
                "const dt=new w.DataTransfer();"
                f"dt.setData('text/plain',{json.dumps(op['value'])});"
                "return String(d.activeElement.dispatchEvent(new w.ClipboardEvent('paste',{bubbles:true,cancelable:true,clipboardData:dt})));})()"
            )
            res = _run_osascript(_js_exec_applescript(node_id, txt_js))
            if res != "true":
                return {
                    "mode": "apply",
                    "ok": False,
                    "error": f"text paste failed at {cell}: {res}",
                    "executed": executed,
                    "verify_png": "",
                }
            executed.append(f"text:{cell}:{res}")

    # 轮询等待「已保存」并回读 canvas[1]（不再盲目 delay 1.2s）
    deadline = time.monotonic() + save_timeout_s
    parsed = _read_canvas_snapshot(node_id)
    while not parsed.get("saved") and time.monotonic() < deadline:
        time.sleep(0.5)
        parsed = _read_canvas_snapshot(node_id)

    canvas_changed = (not has_image_op) or (
        bool(parsed.get("png")) and parsed.get("png") != before_snap.get("png")
    )
    if parsed.get("png"):
        verify_png.parent.mkdir(parents=True, exist_ok=True)
        verify_png.write_bytes(base64.b64decode(parsed["png"]))

    ok = bool(parsed.get("saved")) and canvas_changed and not parsed.get("error")
    out: dict[str, Any] = {
        "mode": "apply",
        "ok": ok,
        "saved_badge": bool(parsed.get("saved")),
        "canvas_changed": canvas_changed,
        "executed": executed,
        "verify_png": str(verify_png) if parsed.get("png") else "",
    }
    if parsed.get("error"):
        out["error"] = parsed["error"]
    elif has_image_op and not canvas_changed:
        out["error"] = "canvas[1] pixel unchanged after image paste"
    return out
