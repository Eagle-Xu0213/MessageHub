"""Mail presentation uses fictional data and never connects to SMTP."""
from messagehub import mail


def test_full_content_and_escaping():
    task = {'title': '整理<报告>', 'text': '@同学 请整理报告', 'status': 'in_progress',
            'locations': [{'name': 'A&B'}, {'name': '会议室'}], 'conversation_name': '虚构群',
            'sender_name': '同事', 'sent_at': '2026-11-29T09:00:00+08:00'}
    reviews = [dict(task, title=f'确认事项{i}', reason='提及本人，行动不明确') for i in range(25)]
    body = mail.render_digest_html({'groups': {'': [task]}, 'reviews': reviews,
        'stats': {'open': 1, 'review': 25, 'groups': 1}, 'generated_at': '2026-11-29T10:00:00+08:00'})
    for text in ['整理&lt;报告&gt;', 'A&amp;B、会议室', '进行中', '未设置', '来源原文',
                 '确认事项24', '待确认，尚未加入待办', '提及了你，尚不明确需要做什么', '未分类']:
        assert text in body
    assert '最近一小时' not in body and '已闭环' not in body
    assert '<报告>' not in body
    assert body.count('状态：待确认，尚未加入待办') == 25
    manual = mail._event_row({'title': '手工事项', 'conversation_name': '手动创建'})
    assert '手工事项' in manual and '来源：手动创建' in manual and ' · ' not in manual
    assert '来源原文' not in mail._event_row({'title': '相同正文', 'text': '相同正文'})
    assert '旧调用原文' in mail._event_row({'text': '旧调用原文'})


def test_subjects_empty_and_repeated_sends(monkeypatch):
    monkeypatch.setattr(mail, 'task_email_preferences', lambda: (True, True))
    sent = []
    monkeypatch.setattr(mail, '_send_html', lambda subject, body: sent.append((subject, body)) or {'sent': True})
    assert not mail.send_digest_email({'stats': {'resolved': 2}})['sent']
    assert not mail.send_digest_email({'groups': {}, 'reviews': [], 'stats': {'open': 99, 'review': 99}})['sent']
    task = {'title': '确认安排', 'text': '原文', 'status': 'review'}
    payload = {'groups': {}, 'reviews': [task], 'stats': {'open': 0, 'review': 1, 'groups': 0}}
    for _ in range(2):
        assert mail.send_digest_email(payload)['sent']
    assert len(sent) == 2
    assert sent[0][0] == '[MessageHub] 待确认信息汇总 · 1 项'
    assert '确认安排' in sent[0][1] and '无待处理事项' not in sent[0][1]
    payload.update(groups={'材料': [dict(task, status='pending')]}, stats={'open': 1, 'review': 1, 'groups': 1})
    mail.send_digest_email(payload)
    assert sent[-1][0] == '[MessageHub] 待办汇总 · 未完成 1 项 / 待确认 1 项'
    mail.send_urgent_email({'event': {'title': '编辑后的标题', 'text': '@同学', 'deadline': '2026-11-29T18:00:00+08:00'}})
    assert '编辑后的标题' in sent[-1][0] and '2026-11-29 18:00截止' in sent[-1][0]
    assert '生成时间' in sent[-1][1] and '24 小时内截止' in sent[-1][1]
