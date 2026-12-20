from pathlib import Path
import cv2
import numpy as np

def write_image(filename, image, params=None):
    path = Path(filename)
    ok, data = cv2.imencode(path.suffix, image, params or [])
    if not ok:
        raise OSError(f'Image encoding failed: {path}')
    path.write_bytes(data.tobytes())
    return True

def read_image(filename, flags=cv2.IMREAD_COLOR):
    data = np.frombuffer(Path(filename).read_bytes(), dtype=np.uint8)
    return cv2.imdecode(data, flags)
