import os
from pathlib import Path
import uuid
import cv2
import numpy as np


def write_image(filename, image, params=None):
    path = Path(filename)
    ok, data = cv2.imencode(path.suffix, image, params or [])
    if not ok:
        raise OSError(f"Image encoding failed: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(data.tobytes())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return True


def read_image(filename, flags=cv2.IMREAD_COLOR):
    raw = Path(filename).read_bytes()
    if not raw:
        return None
    data = np.frombuffer(raw, dtype=np.uint8)
    return cv2.imdecode(data, flags)
