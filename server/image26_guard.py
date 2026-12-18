"""FrameWeave Image 2.6 admission check. Run under the existing job-write transaction."""
import hashlib
import json
import re
from pathlib import Path

from . import local_io

PRESETS = ('codex-image-v1', 'codex-edit-v1')
ACTIVE = ('queued', 'assigned', 'running', 'collecting')
NOTICE = 'image26-single'
DUPLICATE = '相同的 Image 2.6 任务已在排队或生成中，请到「我的任务」查看进度。修改提示词、参考图或尺寸后可以提交新任务。'
TITLE = 'Image 2.6 相同任务只需提交一次'
PARAGRAPHS = [
    '近期这个账号在上一条任务完成前，多次提交了相同的 Image 2.6 任务。',
    'Image 2.6 的出图一致性较好，不建议重复提交相同任务。提交后请到「我的任务」查看进度，避免重复占用队列。',
    '排队或生成期间，系统会拦截相同任务。需要不同效果时，可以调整提示词、参考图或尺寸再提交。任务失败后可以重试。'
]


def text_key(p):
    # Only effective inputs used by the subscription runner. Output width and height
    # can change on completion. The requested dimensions remain authoritative.
    return (
        str(p.get('prompt') or '').replace('\r\n', '\n').strip(),
        p.get('requested_width', p.get('width')),
        p.get('requested_height', p.get('height')),
        p.get('input_mode') or 'reference',
        p.get('target_worker_id') or None,
    )


def image_ids(p, primary=None):
    return tuple(p.get('image_ids') or ([primary] if primary else []))


def record_digest(c, mid, size, digest):
    # Reference uploads are immutable. Persist the digest in the upload transaction
    # so queue admission never has to read a file from a remote drive.
    if not local_io.ENABLED:
        c.execute("INSERT INTO reference_hashes(media_id,size,digest) VALUES(?,?,?)",
                  (mid, size, digest))


def reference_info(c, uid, ids):
    if not ids:
        return {}
    q = ','.join('?' for _ in ids)
    if local_io.ENABLED and getattr(c, 'dialect', None) == 'postgresql':
        select = """SELECT m.id,m.path,m.size,g.digest FROM media m
            LEFT JOIN public.frameweave_objects g ON g.media_id=m.id AND g.bytes=m.size """
    else:
        select = """SELECT m.id,m.path,m.size,h.digest FROM media m
            LEFT JOIN reference_hashes h ON h.media_id=m.id AND h.size=m.size """
    sql = select + f'WHERE m.user_id=? AND m.job_id IS NULL AND m.id IN ({q})'
    return {r['id']: dict(r) for r in c.execute(sql, (uid, *ids)).fetchall()}


def file_hash(row):
    value = row['digest']
    if value and re.fullmatch('[0-9a-f]{64}', value):
        return value
    # Only re-uploads with equal sizes and a missing index digest need a local read.
    # Never access a shared path inside the queue transaction.
    if not local_io.ENABLED:
        return None
    try:
        file = Path(local_io.local_path(row['path']))
        if not file.resolve().is_relative_to(local_io.LIVE.resolve()):
            return None
        if file.stat().st_size != row['size']:
            return None
        with file.open('rb') as f:
            row['digest'] = hashlib.file_digest(f, 'sha256').hexdigest()
        return row['digest']
    except (OSError, ValueError, local_io.Pending):
        return None


def same_refs(a, b, metadata):
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if x == y:
            continue
        left, right = metadata.get(x), metadata.get(y)
        if not left or not right or left['size'] != right['size']:
            return False
        digest = file_hash(left)
        if not digest or digest != file_hash(right):
            return False
    return True


def duplicate(c, uid, preset, params):
    """Return the current user's existing job id, or None. No work is submitted."""
    if preset not in PRESETS or params.get('expansion_only'):
        return None
    source, ids = text_key(params), image_ids(params)
    if not source[0] or (preset == 'codex-edit-v1' and not ids):
        return None
    others = []
    for row in c.execute("""SELECT id,params,image_id FROM jobs
            WHERE user_id=? AND preset=? AND status IN ('queued','assigned','running','collecting')
            AND COALESCE(cancel_requested,0)=0 AND trashed_at IS NULL ORDER BY created,id""",
            (uid, preset)).fetchall():
        p = json.loads(row['params'])
        if source != text_key(p):
            continue
        ref = image_ids(p, row['image_id'])
        if ref == ids:
            return row['id']
        if len(ref) == len(ids):
            others.append((row['id'], ref))
    if others:
        all_ids = set(ids)
        for _, ref in others:
            all_ids.update(ref)
        metadata = reference_info(c, uid, sorted(all_ids))
        for jid, ref in others:
            if same_refs(ids, ref, metadata):
                return jid
    return None


def notice_state(c, uid):
    record = c.execute("""SELECT 1 FROM notice_recipients n
        WHERE n.user_id=? AND n.notice_id=? AND NOT EXISTS (
            SELECT 1 FROM notice_dismissals d
            WHERE d.user_id=n.user_id AND d.notice_id=n.notice_id)""", (uid, NOTICE)).fetchone()
    result = {'account': uid, 'muted': not bool(record)}
    if record:
        result['notice'] = {'title': TITLE, 'paragraphs': PARAGRAPHS}
    return result
