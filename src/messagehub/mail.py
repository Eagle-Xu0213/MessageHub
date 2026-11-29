"""任务邮件：当前待办和待确认信息每小时汇总，24 小时内到期单独提醒。

当前自动调用方为 task_runtime；下方每日简报函数仅保留兼容旧调用。

为什么用邮件：没有具体时间的事件不适合塞进日历，而邮件能被各种
AI 助手读取并统一规划日程——简报发到邮箱，后续处理交给读邮件的工具。

配置（.env，全部可选；不配则只在网页显示简报，不发信）：
  MESSAGEHUB_EMAIL_ENABLED=1
  SMTP_HOST=smtp.example.com
  SMTP_PORT=465
  SMTP_USER=your-account@example.com
  SMTP_PASS=<邮箱授权码，不是登录密码>
  BRIEF_TO=your-inbox@example.com

旧简报钩子保留兼容，不属于当前自动推送路径。
"""
from __future__ import annotations

import html
import json
import tempfile
import threading
import os
import smtplib
import ssl
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from typing import Any, Dict, Optional

# 显式加载项目 .env（工作目录无关）
try:
    from dotenv import load_dotenv
    _p = Path(__file__).resolve().parents[2] / ".env"
    if _p.exists() and os.environ.get('MESSAGEHUB_DISABLE_DOTENV') != '1':
        load_dotenv(str(_p), override=False)
except ImportError:
    pass


_settings_lock = threading.Lock()


def _settings_path() -> Path:
    from messagehub.config import DB_PATH
    return DB_PATH.parent / "email_settings.json"


def _settings() -> dict:
    try:
        return json.loads(_settings_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {
            "enabled": os.getenv("MESSAGEHUB_EMAIL_ENABLED") == "1",
            "host": os.getenv("SMTP_HOST", ""),
            "port": os.getenv("SMTP_PORT", "465"),
            "user": os.getenv("SMTP_USER", ""),
            "pass": os.getenv("SMTP_PASS", ""),
            "to": os.getenv("BRIEF_TO", ""),
        }
    except (OSError, ValueError):
        return {"enabled": False}


def _ready(cfg: dict) -> bool:
    try:
        return 1 <= int(cfg["port"]) <= 65535 and all(
            cfg[key].strip() for key in ("host", "user", "pass", "to")
        )
    except (KeyError, TypeError, ValueError):
        return False


def public_settings() -> dict:
    cfg = _settings()
    return {
        **{key: cfg.get(key, "") for key in ("host", "port", "user", "to")},
        "enabled": bool(cfg.get("enabled")),
        "has_password": bool(cfg.get("pass")),
        "urgent_enabled": cfg.get("urgent_enabled", True),
        "digest_frequency": cfg.get("digest_frequency", "hourly"),
    }


def save_settings(data: dict) -> None:
    if not isinstance(data, dict) or type(data.get("enabled")) is not bool:
        raise ValueError("请选择是否启用邮件通知。")
    cfg = {"enabled": data["enabled"]}
    for key in ("host", "port", "user", "pass", "to"):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > 512 or any(c in value for c in "\r\n\x00"):
            raise ValueError("邮件配置格式无效。")
        cfg[key] = value.strip()
    if cfg["port"] and (not cfg["port"].isdigit() or not 1 <= int(cfg["port"]) <= 65535):
        raise ValueError("SMTP 端口需在 1 至 65535 之间。")
    with _settings_lock:
        old = _settings()
        cfg["urgent_enabled"] = data.get("urgent_enabled", old.get("urgent_enabled", True))
        cfg["digest_frequency"] = data.get("digest_frequency", old.get("digest_frequency", "hourly"))
        if type(cfg["urgent_enabled"]) is not bool or cfg["digest_frequency"] not in ("off", "hourly"):
            raise ValueError("请选择有效的邮件通知选项。")
        if not cfg["pass"]:
            if cfg["host"] == old.get("host") and cfg["user"] == old.get("user"):
                cfg["pass"] = old.get("pass", "")
        if cfg["enabled"] and not _ready(cfg):
            raise ValueError("启用邮件通知前，请填写 SMTP 设置、授权码和收件邮箱。")
        path = _settings_path()
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                         dir=path.parent, delete=False) as handle:
            temp = Path(handle.name)
            try:
                json.dump(cfg, handle, ensure_ascii=False)
                handle.close()
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)


def email_status() -> str:
    cfg = _settings()
    if not cfg.get("enabled"):
        return "disabled"
    return "ready" if _ready(cfg) else "incomplete"


def task_email_preferences() -> tuple[bool, bool]:
    cfg = _smtp_config()
    if not cfg:
        return False, False
    return cfg.get("urgent_enabled", True), cfg.get("digest_frequency", "hourly") == "hourly"


def _smtp_config() -> Optional[Dict[str, Any]]:
    cfg = _settings()
    return cfg if cfg.get("enabled") and _ready(cfg) else None


def render_brief_html(brief: Dict[str, Any]) -> str:
    """简报 → 邮件 HTML（分栏、字段可溯源，邮件客户端里也好读）。"""
    from html import escape as e

    def item(ev: Dict[str, Any]) -> str:
        ddl = f'<div style="color:#d9381e;font-size:12px;margin-top:4px;">⏰ {e(ev["deadline"])}</div>' if ev.get("deadline") else ""
        rep = f'<div style="color:#389e0d;font-size:12px;margin-top:4px;">↳ 用户已回复：{e(ev["reply_evidence"])}</div>' if ev.get("reply_evidence") else ""
        return (
            f'<div style="padding:8px 0;border-bottom:1px solid #eee;">'
            f'<div style="font-size:12px;color:#8a94a6;">'
            f'<b style="color:#4f46e5;">{e(ev["group"])}</b> · {e(ev["sender"])} · {e((ev["sent_at"] or "")[:16])}</div>'
            f'<div style="font-size:14px;color:#333;margin-top:2px;">{e(ev["text"])}</div>'
            f'{ddl}{rep}</div>'
        )

    s = brief.get("sections", {})
    st = brief.get("stats", {})
    todo_html = "".join(item(x) for x in s.get("todos", [])) or '<div style="color:#999;">今日暂无待办</div>'
    reply_html = "".join(item(x) for x in s.get("replies", [])) or '<div style="color:#999;">暂无待回复消息</div>'
    notice_html = "".join(item(x) for x in s.get("notices", [])) or '<div style="color:#999;">今日暂无通知</div>'
    resolved_html = "".join(item(x) for x in s.get("resolved", []))

    resolved_block = ""
    if s.get("resolved"):
        resolved_block = (
            '<h3 style="color:#389e0d;font-size:15px;margin:20px 0 8px;">✅ 已处理事项</h3>'
            + resolved_html)

    return f"""<div style="font-family: -apple-system, 'Microsoft YaHei', sans-serif; max-width:640px; margin:0 auto; color:#2c3e50;">
  <h2 style="color:#1a73e8;">📋 MessageHub 每日简报 · {e(brief.get("date", ""))}</h2>
  <div style="background:#f0fdf4;border-left:4px solid #16a34a;padding:12px 14px;border-radius:8px;font-size:14px;line-height:1.7;margin:14px 0;">
    {e(brief.get("ai_summary", ""))}
  </div>
  <div style="font-size:12px;color:#8a94a6;margin-bottom:16px;">
    待办 {st.get("todos", 0)} · 需回复 {st.get("replies", 0)} · 通知 {st.get("notices", 0)} · 已闭环 {st.get("resolved", 0)}
  </div>
  <h3 style="color:#d9381e;font-size:15px;margin:16px 0 8px;">🔴 待办（需要你动手）</h3>
  {todo_html}
  <h3 style="color:#d48806;font-size:15px;margin:20px 0 8px;">🟡 需你回复</h3>
  {reply_html}
  <h3 style="color:#1668dc;font-size:15px;margin:20px 0 8px;">🔵 通知</h3>
  {notice_html}
  {resolved_block}
  <hr style="margin-top:24px;border:none;border-top:1px solid #eee;">
  <div style="font-size:11px;color:#aaa;">
    由 MessageHub 规则引擎自动生成（{e(brief.get("generated_at", ""))}）·
    事件来自真实群消息，可在 http://127.0.0.1:8000/brief 溯源 ·
    此邮件同时送达配置的收件箱，供后续日程规划使用
  </div>
</div>"""


def send_brief_email(brief: Dict[str, Any], force: bool = False) -> Dict[str, Any]:
    """发送简报邮件。返回 {sent, detail}。

    force=True 忽略"空简报不发"的保护（手动重发用）。
    """
    cfg = _smtp_config()
    if not cfg:
        return {"sent": False, "detail": "邮件服务未配置，请在「设置 → 邮件通知」或 .env 中完善 SMTP 配置。"}

    stats = brief.get("stats", {})
    if not force and not any(stats.get(k) for k in ("todos", "replies", "notices")):
        return {"sent": False, "detail": "暂无新事项，本次不发送邮件。"}

    date = brief.get("date", "")
    n = stats.get("todos", 0) + stats.get("replies", 0) + stats.get("notices", 0)
    subject = f"[MessageHub] 每日简报 {date} · 待办{stats.get('todos', 0)}/通知{stats.get('notices', 0)}"

    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = cfg["user"]
    msg["To"] = cfg["to"]
    msg.attach(MIMEText(render_brief_html(brief), "html", "utf-8"))

    try:
        with smtplib.SMTP_SSL(cfg["host"], int(cfg["port"]), timeout=20, context=ssl.create_default_context()) as s:
            s.login(cfg["user"], cfg["pass"])
            s.sendmail(cfg["user"], [cfg["to"]], msg.as_string())
        print(f"[brief-mail] 已发送 {subject} → {cfg['to']}")
        return {"sent": True, "detail": f"{subject} → {cfg['to']}"}
    except Exception as e:
        return {"sent": False, "detail": type(e).__name__}


def _task_title(event):
    return (event.get("title") or "").strip() or (event.get("text") or "").strip() or "未命名事项"


def _display_time(value):
    return str(value or "").replace("T", " ")[:16]


def _event_row(ev: Dict[str, Any], show_tag: bool = False) -> str:
    """Shared task presentation for current summaries and deadline reminders."""
    from html import escape as e
    title = _task_title(ev)
    status = {"pending": "待处理", "accepted": "已接受", "in_progress": "进行中",
              "review": "待确认，尚未加入待办"}.get(ev.get("status"))
    lines = []
    if status:
        lines.append("状态：" + e(status))
    lines.append("截止：" + e(_display_time(ev.get("deadline")) or "未设置"))
    places = [x.get("name", "") if isinstance(x, dict) else str(x)
              for x in ev.get("locations") or []]
    if any(places):
        lines.append("地点：" + e("、".join(x for x in places if x)))
    source = [ev.get("conversation_name"), ev.get("sender_name"),
              _display_time(ev.get("sent_at"))]
    if ev.get("conversation_name") == "手动创建" or ev.get("reason") == "手动创建":
        lines.append("来源：手动创建")
    elif any(source[:2]):
        lines.append("来源：" + e(" · ".join(str(x) for x in source if x)))
    if ev.get("status") == "review":
        reason = ev.get("reason") or "请核对原文，确认是否加入待办"
        if reason == "提及本人，行动不明确":
            reason = "提及了你，尚不明确需要做什么"
        lines.append("待确认原因：" + e(reason))
    if ev.get("urgent_reason"):
        lines.append("提醒原因：" + e(ev["urgent_reason"]))
    original = (ev.get("text") or "").strip()
    if original and original != title:
        lines.append("来源原文：" + e(original))
    if ev.get("status") == "review":
        lines.append("请在工作台确认是否加入待办。")
    return ('<div style="padding:12px 0;border-bottom:1px solid #eee;overflow-wrap:anywhere;word-break:break-word;">'
            + '<div style="font-size:16px;font-weight:bold;white-space:pre-wrap;">' + e(title) + '</div>'
            + '<div style="font-size:13px;line-height:1.8;white-space:pre-wrap;">'
            + '<br>'.join(lines) + '</div></div>')


def _mail_footer():
    return ('<hr style="margin-top:24px;border:none;border-top:1px solid #eee;">'
            '<p><a href="http://127.0.0.1:8000/">打开本机工作台</a></p>'
            '<p style="font-size:12px;color:#777;">工作台链接仅在运行 MessageHub 的电脑上可用。</p>')


def _mail_shell(body):
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1"></head>'
            '<body style="margin:0;padding:16px;">'
            '<div style="font-family:Arial,Microsoft YaHei,sans-serif;max-width:640px;'
            'margin:0 auto;color:#2c3e50;line-height:1.7;overflow-wrap:anywhere;">'
            + body + '</div></body></html>')


def render_digest_html(payload: Dict[str, Any]) -> str:
    """Render all current unfinished tasks and full review items."""
    from html import escape as e
    groups = payload.get("groups") or {}
    st = payload.get("stats") or {}
    reviews = payload.get("reviews") or []
    title = "待办汇总" if st.get("open") else "待确认信息汇总"
    blocks = ['<h2>' + title + '</h2>',
              '<p>生成时间：' + e(_display_time(payload.get("generated_at"))) + '</p>',
              '<p>截至发送时的全部未完成待办和待确认信息，包含此前已提醒、尚未完成的事项。</p>',
              f'<p>未完成 {st.get("open", 0)} 项 · 待确认 {st.get("review", 0)} 项 · 待办分类 {st.get("groups", 0)} 个</p>']
    for category, tasks in groups.items():
        if tasks:
            blocks.append('<h3>' + e(category or "未分类") + f'（{len(tasks)} 项）</h3>')
            blocks.extend(_event_row(task) for task in tasks)
    if reviews:
        blocks.append(f'<h3>待确认信息（{len(reviews)} 项）</h3>')
        blocks.extend(_event_row(dict(task, status="review")) for task in reviews)
    elif st.get("review"):
        # Compatibility with older callers which provide only a review count.
        blocks.append(f'<p>另有 {st["review"]} 条待确认信息，请在工作台查看。</p>')
    blocks.append(_mail_footer())
    blocks.append('<p style="font-size:12px;color:#777;">未完成或待确认信息将继续按小时提醒；两者均为空时停止发送。</p>')
    return _mail_shell(''.join(blocks))


def render_urgent_html(payload: Dict[str, Any]) -> str:
    """Render a single deadline reminder using the same task fields."""
    from html import escape as e
    ev = payload.get("event") or {}
    generated = payload.get("generated_at") or ev.get("generated_at")
    if not generated:
        from messagehub.config import now_cn_iso
        generated = now_cn_iso()
    return _mail_shell('<h2 style="color:#d9381e;">待办将在 24 小时内截止</h2>'
        + '<p>生成时间：' + e(_display_time(generated)) + '</p>'
        + _event_row(dict(ev, urgent_reason=ev.get("urgent_reason") or "24 小时内截止"))
        + _mail_footer()
        + '<p style="font-size:12px;color:#777;">同一事项、同一截止时间仅成功发送一次到期提醒；未完成前仍会出现在每小时汇总中。</p>')


def _send_html(subject: str, html_body: str) -> Dict[str, Any]:
    cfg = _smtp_config()
    if not cfg:
        return {"sent": False, "detail": "SMTP 未配置"}
    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = cfg["user"]
    msg["To"] = cfg["to"]
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    try:
        with smtplib.SMTP_SSL(cfg["host"], int(cfg["port"]), timeout=20, context=ssl.create_default_context()) as s:
            s.login(cfg["user"], cfg["pass"])
            s.sendmail(cfg["user"], [cfg["to"]], msg.as_string())
        return {"sent": True, "detail": "邮件已发送"}
    except Exception as e:
        print(f"[brief-mail] 发送失败: {type(e).__name__}: {e}")
        return {"sent": False, "detail": f"{type(e).__name__}: {e}"}


def send_digest_email(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not task_email_preferences()[1]:
        return {"sent": False, "detail": "待办汇总邮件已关闭"}
    st = dict(payload.get("stats", {}))
    if "groups" in payload:
        st['open'] = sum(len(tasks) for tasks in payload['groups'].values())
        st['groups'] = sum(bool(tasks) for tasks in payload['groups'].values())
    if "reviews" in payload:
        st['review'] = len(payload['reviews'])
    payload = dict(payload, stats=st)
    if not st.get("open") and not st.get("review"):
        return {"sent": False, "detail": "暂无新事项，本次不发送邮件。"}
    if st.get("open"):
        subject = f"[MessageHub] 待办汇总 · 未完成 {st['open']} 项 / 待确认 {st.get('review', 0)} 项"
    else:
        subject = f"[MessageHub] 待确认信息汇总 · {st['review']} 项"
    return _send_html(subject, render_digest_html(payload))


def send_urgent_email(payload: Dict[str, Any]) -> Dict[str, Any]:
    if not task_email_preferences()[0]:
        return {"sent": False, "detail": "紧急邮件已关闭"}
    ev = payload.get("event", {})
    deadline = _display_time(ev.get("deadline")) or "未设置截止时间"
    subject = f"[MessageHub] 到期提醒 · {_task_title(ev)[:60]} · {deadline}截止"
    return _send_html(subject, render_urgent_html(payload))


def register() -> None:
    """把本模块注册为调度器通知钩子（幂等）。"""
    from messagehub.schedule import register_notify_hook
    register_notify_hook(send_brief_email)
