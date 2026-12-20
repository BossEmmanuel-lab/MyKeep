import uuid
from pathlib import Path

from django.conf import settings

from ..logging_utils import log_app_event
from ..validators import validate_and_sanitize_image


def store_uploaded_file(uploaded_file, folder='uploads'):
    """Validate magic bytes, strip EXIF, re-encode image safely, and store on local disk."""
    clean_bytes, ext = validate_and_sanitize_image(uploaded_file)
    local_name = f"{uuid.uuid4().hex}{ext}"

    target_dir = Path(settings.MEDIA_ROOT) / folder
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / local_name
    target_path.write_bytes(clean_bytes)
    log_app_event('file_uploaded', details=f'folder={folder} bytes={len(clean_bytes)} ext={ext}')
    return f"{settings.MEDIA_URL.rstrip('/')}/{folder}/{local_name}"
