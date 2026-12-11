"""MessageHub FastAPI 入口：只负责组装路由与生命周期，业务逻辑在各 router。

启动：uvicorn messagehub.app:app（见 启动 MessageHub.bat / README §1）
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import Environment, FileSystemLoader
from contextlib import asynccontextmanager

from messagehub.config import BASE_DIR, CN_TZ, DB_PATH, STATIC_DIR, TEMPLATES_DIR, WATCH_DIR
from messagehub.database import get_db, init_db
from messagehub.pipeline.watcher import scan_directory, get_latest_capture_status
from messagehub.pipeline.importer import make_fingerprint, insert_messages
from messagehub.pipeline.live import get_collector
from messagehub.routers import brief, live, tasks, scope
from messagehub import personal, schedule
from messagehub import mail as brief_mail
from messagehub.llm import settings as ai_settings
from messagehub import update
from messagehub import task_pipeline, task_runtime

app = FastAPI(title="MessageHub", version=update.__version__)


@asynccontextmanager
async def _combined_lifespan(_app: FastAPI):
    """唯一的 lifespan：同时启停实时采集器与简报调度器。

    背景（2026-11-18 复盘，回归修复）：原 live.register_startup_hook 与
    schedule.register_startup_hook 各自执行 `app.router.lifespan_context = ...`，
    后注册的 schedule 覆盖了 live——P2 重构（2b22aaa）起采集器自启动静默丢失。
    规则来源 RULES.md #5 单一事实来源：lifespan 只在这一处组装。
    """
    # ---- startup ----
    try:
        get_collector().start()
        print("[live] 实时采集已自动启动")
    except Exception as e:
        print(f"[live] 自动启动失败：{e}")
    try:
        task_runtime.get_scheduler().start()
        print("[brief-scheduler] 调度器已自动启动")
    except Exception as e:
        print(f"[brief-scheduler] 自动启动失败：{e}")
    yield
    # ---- shutdown ----
    try:
        get_collector().stop()
        print("[live] 实时采集已停止")
    except Exception as e:
        print(f"[live] 停止采集失败：{e}")
    try:
        task_runtime.get_scheduler().stop()
        print("[brief-scheduler] 调度器已停止")
    except Exception as e:
        print(f"[brief-scheduler] 停止调度器失败：{e}")


app.router.lifespan_context = _combined_lifespan

# 模板和静态文件
templates_env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

# 路由组装
app.include_router(tasks.router)
app.include_router(live.router)
app.include_router(brief.router)
app.include_router(scope.router)
# lifespan 统一在上方 _combined_lifespan 组装（采集器 + 调度器），
# 勿再对各模块的 register_startup_hook 赋值 lifespan_context（会互相覆盖，2026-11-18 回归教训）
brief_mail.register()  # 邮件桥：简报有实质内容时自动发到配置的收件箱

init_db()
task_pipeline.initialize_database(DB_PATH)


# ==================== 首页 / 健康 / 导入 / 扫描 ====================

@app.get("/dsh/todos", response_class=HTMLResponse)
@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    """首页工作台"""
    conn = get_db()
    cursor = conn.cursor()

    # 统计信息
    cursor.execute("SELECT COUNT(*) FROM messages")
    total_messages = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM personal_tasks WHERE status IN ('pending', 'accepted', 'in_progress')")
    pending_tasks = cursor.fetchone()[0]

    cursor.execute("SELECT COUNT(*) FROM personal_tasks WHERE status = 'completed'")
    completed_tasks = cursor.fetchone()[0]

    # 今日摘要：今天导入的消息数
    cursor.execute("SELECT COUNT(*) FROM messages WHERE source_platform = 'wechat' AND sent_at >= ?",
                   (datetime.now(CN_TZ).strftime("%Y-%m-%d"),))
    today_messages = cursor.fetchone()[0]

    # 今日各群消息数（首页群列表面板：真实计数，按量排序）
    cursor.execute(
        "SELECT conversation_name, COUNT(*) AS cnt FROM messages "
        "WHERE sent_at >= ? AND conversation_name != '' "
        "GROUP BY conversation_name ORDER BY cnt DESC LIMIT 12",
        (datetime.now(CN_TZ).strftime("%Y-%m-%d"),))
    today_by_group = cursor.fetchall()

    # 采集状态
    cursor.execute("SELECT status, COUNT(*) FROM capture_runs GROUP BY status")
    capture_stats = {row[0]: row[1] for row in cursor.fetchall()}

    # 采集异常群数（error/partial 的轮次）
    cursor.execute("SELECT COUNT(*) FROM capture_runs WHERE status IN ('error','partial')")
    capture_errors = cursor.fetchone()[0]

    cursor.execute("SELECT DISTINCT conversation_name FROM messages")
    conversations = [row['conversation_name'] for row in cursor.fetchall()]

    conn.close()

    template = templates_env.get_template("index.html")

    return HTMLResponse(
        content=template.render(
            total_messages=total_messages,
            pending_tasks=pending_tasks,
            completed_tasks=completed_tasks,
            today_messages=today_messages,
            capture_stats=capture_stats,
            capture_errors=capture_errors,
            conversations=conversations[:10],  # 最近 10 个群
            today_by_group=today_by_group,
            app_version=update.__version__,
            dsh_todos=request.url.path == "/dsh/todos",
            dsh_embed=request.query_params.get("embed") == "dsh",
            mira_embed=request.query_params.get("embed") == "mira",
        )
    )


@app.get("/api/dashboard/capture")
async def dashboard_capture():
    """Report the last fully processed snapshot and whether it covers the saved scope."""
    watched = bool(personal.WORK_GROUPS or personal.WATCH_GROUPS or
                   personal.WORK_CONTACTS or personal.WATCH_CONTACTS)
    runtime = BASE_DIR / "runtime"
    path = runtime / "moect_live_state.json"
    stamp = None
    status = "unknown"
    phase = "waiting"
    try:
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            state = {}
        try:
            attempt = json.loads((runtime / "moect_snapshot_attempt.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            attempt = {}
        stats = state.get("last_stats") or {}
        if state.get("processed_generation") and state.get("snapshot_completed_at"):
            stamp = _capture_time(state["snapshot_completed_at"])
        scope_time = personal.scope_updated_at()
        headless_failed = attempt.get("ok") is False and (
            not stamp or _capture_time(attempt["finished_at"]) > stamp
        )
        if stats.get("failed") or state.get("refresh_failed") or headless_failed:
            status, phase = "error", "failed"
        elif not stamp or (scope_time and stamp <= _capture_time(scope_time)):
            phase = "waiting"
        elif not timedelta(0) <= datetime.now(CN_TZ) - stamp < timedelta(minutes=15):
            phase = "delayed"
        elif not stats.get("drained"):
            phase = "waiting"
        else:
            status, phase = "ok", "normal"
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        phase = "unavailable"
    return {
        "status": status, "phase": phase if watched else "unselected",
        "last_sync": stamp.isoformat() if stamp else None, "tool": "Moect",
        "identity_configured": personal.IDENTITY_CONFIGURED,
        "scope_selected": watched,
    }


def _capture_time(value: str) -> datetime:
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=CN_TZ)


def _check_local_email_request(request: Request, *, writing: bool = False) -> None:
    host = request.headers.get("host")
    if host not in ("localhost:8000", "127.0.0.1:8000"):
        raise HTTPException(403, "请在本机工作台配置邮件通知")
    if writing and request.headers.get("origin") != f"http://{host}":
        raise HTTPException(403, "请从本机设置页面保存")


def _check_identity_request(request: Request, *, writing: bool = False) -> None:
    host = request.url.hostname
    if host not in ("localhost", "127.0.0.1", "::1"):
        raise HTTPException(403, "请在本机工作台配置身份")
    if writing and request.headers.get("origin") != f"{request.url.scheme}://{request.url.netloc}":
        raise HTTPException(403, "请从本机工作台保存")


def _check_local_llm_request(request: Request, *, writing: bool = False) -> None:
    host = request.headers.get("host")
    if host not in ("localhost:8000", "127.0.0.1:8000"):
        raise HTTPException(403, "请在本机工作台配置 AI")
    if writing and request.headers.get("origin") != f"http://{host}":
        raise HTTPException(403, "请从本机设置页面保存")


@app.get("/api/settings/identity")
async def identity_settings(request: Request):
    _check_identity_request(request)
    return JSONResponse(personal.public_identity(), headers={"Cache-Control": "no-store"})


@app.put("/api/settings/identity")
async def update_identity_settings(request: Request):
    _check_identity_request(request, writing=True)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "需要 JSON 格式")
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError
        names = {}
        for key in ("nicknames", "sender_names"):
            values = payload.get(key, [])
            if (not isinstance(values, list) or len(values) > 20 or
                    any(not isinstance(v, str) or len(v) > 100 for v in values)):
                raise ValueError
            names[key] = list(dict.fromkeys(v.strip() for v in values if v.strip()))
        if not any(names.values()):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "请至少填写一个有效的微信昵称或群内发言名") from None
    try:
        data = personal.read_local_config()
        data["identity"] = {**(data.get("identity") or {}), **names}
        personal.write_local_config(data)
    except (OSError, ValueError, TypeError):
        raise HTTPException(500, "无法保存身份，请检查个人配置文件") from None
    return JSONResponse(personal.public_identity(), headers={"Cache-Control": "no-store"})


@app.get("/api/settings/email")
def email_settings(request: Request):
    _check_local_email_request(request)
    return JSONResponse(brief_mail.public_settings(), headers={"Cache-Control": "no-store"})


@app.put("/api/settings/email")
async def update_email_settings(request: Request):
    _check_local_email_request(request, writing=True)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "需要 JSON 格式")
    try:
        brief_mail.save_settings(await request.json())
    except ValueError as exc:
        raise HTTPException(400, str(exc) if type(exc) is ValueError else "邮件配置格式无效") from None
    except OSError:
        raise HTTPException(500, "无法保存邮件配置，请检查运行目录权限") from None
    return JSONResponse(brief_mail.public_settings(), headers={"Cache-Control": "no-store"})


@app.get("/api/settings/llm")
def llm_settings(request: Request):
    _check_local_llm_request(request)
    return JSONResponse(ai_settings.public_settings(), headers={"Cache-Control": "no-store"})


@app.put("/api/settings/llm")
async def update_llm_settings(request: Request):
    _check_local_llm_request(request, writing=True)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "需要 JSON 格式")
    try:
        ai_settings.save_settings(await request.json())
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except OSError:
        raise HTTPException(500, "无法保存 AI 配置，请检查运行目录权限") from None
    return JSONResponse(ai_settings.public_settings(), headers={"Cache-Control": "no-store"})


@app.get("/api/health")
@app.get("/health")
async def health_check():
    """健康检查（两个路径都支持，避免外部探测脚本误判）"""
    return {"status": "ok", "version": update.__version__}


@app.get("/api/version")
async def version_check(refresh: bool = False):
    """本地版本 + 上游最新版本比对。

    refresh=1 强制绕过缓存重查 GitHub；默认 1 小时缓存。
    """
    import anyio
    return await anyio.to_thread.run_sync(lambda: update.get_update_status(force=refresh))


@app.get('/api/update/status')
async def update_status():
    return update.apply_status()


@app.post('/api/update')
async def apply_update(request: Request):
    from urllib.parse import urlsplit
    origin = urlsplit(request.headers.get('origin', ''))
    if origin.scheme != 'http' or origin.hostname not in ('127.0.0.1', 'localhost') or origin.port != 8000:
        raise HTTPException(status_code=403, detail='只能从本机工作台启动更新')
    if request.headers.get('sec-fetch-site') not in (None, 'same-origin'):
        raise HTTPException(status_code=403, detail='只能从本机工作台启动更新')
    if update.sys.platform != 'win32':
        raise HTTPException(status_code=400, detail='一键更新目前仅支持 Windows')
    try:
        update.start_update()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {'state': 'starting'}


@app.post("/api/import")
async def import_messages(file: UploadFile = File(...)):
    """导入 JSONL/JSON/CSV/TXT 消息文件。

    解析与去重统一走 pipeline.importer（指纹算法全项目只有 make_fingerprint
    一套，修复了原实现与主链路指纹不一致导致的跨通道重复入库）。
    """
    if not file.filename.endswith(('.jsonl', '.json', '.csv', '.txt')):
        raise HTTPException(status_code=400, detail="不支持的文件格式")

    try:
        content = await file.read()

        if file.filename.endswith('.jsonl'):
            lines = content.decode('utf-8').strip().split('\n')
            messages = []
            for line in lines:
                if line.strip():
                    try:
                        obj = json.loads(line)
                        if isinstance(obj, dict):
                            obj.setdefault("source_platform", "manual")
                            obj.setdefault("source_method", "manual_import")
                            obj.setdefault("conversation_id", "unknown")
                            obj.setdefault("conversation_name", "manual_import")
                            obj.setdefault("sender_name", "unknown")
                            obj.setdefault("sent_at",
                                           datetime.now(CN_TZ).isoformat())
                            obj.setdefault("message_type", "text")
                            messages.append(obj)
                    except json.JSONDecodeError:
                        continue

        elif file.filename.endswith('.json'):
            data = json.loads(content.decode('utf-8'))
            if isinstance(data, list):
                messages = data
            else:
                messages = [data] if isinstance(data, dict) and "text" in data else []

        else:
            # TXT/CSV：按行处理，每行一条消息文本
            messages = []
            for line in content.decode('utf-8').strip().split('\n'):
                messages.append({
                    "source_platform": "manual",
                    "source_method": "manual_import",
                    "conversation_id": file.filename,
                    "conversation_name": "手动导入",
                    "sender_name": "unknown",
                    "sent_at": datetime.now(CN_TZ).isoformat(),
                    "text": line,
                })

        if not messages:
            raise HTTPException(status_code=400, detail="文件中无有效消息")

        # 统一入库（make_fingerprint + 事务批量插入）
        import sqlite3
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        try:
            stats = insert_messages(conn, messages)
        finally:
            conn.close()

        return JSONResponse({
            "status": "ok",
            "inserted": stats["inserted"],
            "duplicate": stats["duplicate"],
            "total": stats["total"],
        })

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"导入失败：{str(e)}")


@app.post("/api/scan")
async def trigger_scan():
    """手动触发一次目录扫描（自动导入 exports/imports 下新增文件）+ 自动提取任务。"""
    if not WATCH_DIR.exists():
        WATCH_DIR.mkdir(parents=True, exist_ok=True)
    result = scan_directory(str(DB_PATH), str(WATCH_DIR))
    # 扫描后自动运行规则提取（LLM 仅在配置后启用）。
    # 线程池执行：run_extraction 全表扫描 + 每条可能同步调 LLM（15s/条），
    # 在 async 里跑会卡死事件循环（2026-11-19 事故，规则同 brief.py）
    import anyio
    def process_new():
        import sqlite3
        with sqlite3.connect(str(DB_PATH), timeout=30) as conn:
            created = 0
            while True:
                batch = task_pipeline.process_batch(conn)
                created += batch["created"]
                if batch["processed"] < 200:
                    return {"created": created, "merged": 0}
    ext = await anyio.to_thread.run_sync(process_new)
    return JSONResponse({
        "status": result["status"],
        "new": result["new"],
        "duplicate": result["duplicate"],
        "files_seen": result["files_seen"],
        "tasks_created": ext["created"],
        "tasks_merged": ext["merged"],
        "errors": result["errors"],
    })


@app.get("/api/capture-status")
async def capture_status():
    """采集运行状态（区分 成功无新/失败/不完整/未开始）。"""
    runs = get_latest_capture_status(str(DB_PATH))
    # 统计消息覆盖
    conn = get_db()
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM messages")
    total = cur.fetchone()[0]
    cur.execute("SELECT COUNT(DISTINCT conversation_name) FROM messages")
    convs = cur.fetchone()[0]
    conn.close()
    return JSONResponse({
        "runs": runs,
        "total_messages": total,
        "conversation_count": convs,
        "watch_dir": str(WATCH_DIR),
    })


# 测试兼容 re-export（tests/test_p0.py 从这里导入；指纹函数已统一到 importer）
from messagehub.pipeline.importer import make_fingerprint as MessageAdapter  # noqa: E402,F401
