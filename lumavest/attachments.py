"""Private image attachments. Public references are opaque IDs, never paths."""
import base64
import os
import re
from lumavest import paths

MAX_BYTES = 15 * 1024 * 1024

def image_type(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'): return 'image/png'
    if data.startswith(b'\xff\xd8\xff'): return 'image/jpeg'
    if data[:6] in (b'GIF87a', b'GIF89a'): return 'image/gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP': return 'image/webp'
    raise ValueError('仅支持 PNG、JPEG、GIF、WebP 图片')

def save(data):
    import uuid
    if not data or len(data) > MAX_BYTES:
        raise ValueError('图片不能为空或超过 15MB')
    mime = image_type(data)
    ref = uuid.uuid4().hex
    path = paths.attachment_dir() / ref
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as f:
        f.write(data)
    paths.lockdown(path)
    return {'imageRef': ref, 'contentType': mime, 'size': len(data)}

def resolve(ref):
    if not isinstance(ref, str) or not re.fullmatch(r'[0-9a-f]{32}', ref):
        raise ValueError('无效的附件编号，请重新上传图片')
    path = paths.attachment_dir() / ref
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
        raise ValueError('附件不存在或无效')
    return path

def data_url(ref):
    data = resolve(ref).read_bytes()
    return 'data:' + image_type(data) + ';base64,' + base64.b64encode(data).decode('ascii')

def purge_orphans(referenced, older_than):
    """Remove old uploads no longer referenced by a message or preview."""
    removed = 0
    for path in paths.attachment_dir().iterdir():
        if path.name in referenced or not re.fullmatch(r'[0-9a-f]{32}', path.name):
            continue
        try:
            if path.is_file() and not path.is_symlink() and path.stat().st_mtime < older_than:
                path.unlink(); removed += 1
        except OSError:
            continue
    return removed
