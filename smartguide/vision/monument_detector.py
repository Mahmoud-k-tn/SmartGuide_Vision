# vision/monument_detector.py
# On-demand monument detection using an NCNN YOLO model.
# Triggered by the phone when the user enters the 5 m radius of a waypoint.
# Loops on camera frames until the target monument is recognised with
# sufficient confidence, then broadcasts `monument_detected` back to the phone.

import asyncio
import time
import numpy as np

from core.websocket_server import broadcast


# ── Configuration ──────────────────────────────────────────────────────────────

MODEL_PARAM_PATH = 'models/monument_ncnn/model.ncnn.param'
MODEL_BIN_PATH   = 'models/monument_ncnn/model.ncnn.bin'

# Map the model class indices to monument names sent by the phone.
# Adjust to match the class order in your training set.
CLASS_TO_MONUMENT = {
    0: 'parking',
    1: 'reception',
    2: 'soccer_field',
}

# Detection thresholds
CONFIDENCE_THRESHOLD = 0.70   # minimum confidence to accept a detection
DETECTION_TIMEOUT_S  = 15.0   # give up after this many seconds
FRAME_INTERVAL_S     = 0.20   # 5 FPS inference loop


# ── Module-level state ─────────────────────────────────────────────────────────

_active_detections = set()  # monuments currently being detected (anti-spam)


# ── Public API ─────────────────────────────────────────────────────────────────

async def handle_start_detection(target_monument: str, camera) -> None:
    """Entry point called by websocket_server when the phone sends
    {"type": "start_detection", "monument": "..."}.

    Runs the NCNN model on camera frames until either the target monument is
    confidently detected (then broadcasts `monument_detected`) or the timeout
    expires (silently gives up; the phone will retry next time it enters the
    radius).
    """
    target = target_monument.lower().strip()
    if not target:
        return
    if target in _active_detections:
        print(f'[Detect] Already running for {target} -- ignoring duplicate')
        return

    _active_detections.add(target)
    print(f'[Detect] Starting NCNN detection for: {target}')

    try:
        result = await asyncio.get_event_loop().run_in_executor(
            None, _run_detection_loop, target, camera,
        )
        if result is None:
            print(f'[Detect] Timed out without finding {target}')
            return

        monument, confidence = result
        print(f'[Detect] FOUND {monument} (conf={confidence:.2f}) -- notifying phone')
        await broadcast({
            'type':       'monument_detected',
            'monument':   monument,
            'confidence': round(confidence, 3),
        })

    finally:
        _active_detections.discard(target)


# ── Blocking inference loop (runs in a thread pool) ────────────────────────────

def _run_detection_loop(target: str, camera):
    """Read frames from the camera and run NCNN inference until the target
    monument is detected above CONFIDENCE_THRESHOLD or DETECTION_TIMEOUT_S
    seconds elapse. Returns (monument_name, confidence) or None on timeout.
    """
    try:
        import ncnn
    except ImportError as e:
        print(f'[Detect] ncnn import failed: {e}')
        return None

    deadline = time.time() + DETECTION_TIMEOUT_S

    with ncnn.Net() as net:
        try:
            net.load_param(MODEL_PARAM_PATH)
            net.load_model(MODEL_BIN_PATH)
        except Exception as e:
            print(f'[Detect] Model load failed: {e}')
            return None

        while time.time() < deadline:
            ret, frame = camera.read()
            if not ret or frame is None:
                time.sleep(FRAME_INTERVAL_S)
                continue

            preprocessed = _preprocess(frame)
            try:
                output = _infer(net, preprocessed)
            except Exception as e:
                print(f'[Detect] Inference error: {e}')
                time.sleep(FRAME_INTERVAL_S)
                continue

            monument, confidence = _parse_output(output)
            if monument == target and confidence >= CONFIDENCE_THRESHOLD:
                return monument, confidence

            time.sleep(FRAME_INTERVAL_S)

    return None


# ── NCNN helpers ───────────────────────────────────────────────────────────────

def _preprocess(frame):
    """BGR camera frame (H, W, 3) uint8 -> CHW float32 (3, 640, 640) normalised."""
    try:
        import cv2
    except ImportError:
        # Fallback: nearest-neighbour resize with numpy
        return np.transpose(
            _np_resize(frame, 640, 640).astype(np.float32) / 255.0,
            (2, 0, 1),
        )

    resized = cv2.resize(frame, (640, 640))
    chw = np.transpose(resized.astype(np.float32) / 255.0, (2, 0, 1))
    return chw


def _np_resize(image, target_h, target_w):
    src_h, src_w = image.shape[:2]
    row_idx = (np.arange(target_h) * src_h / target_h).astype(np.int32)
    col_idx = (np.arange(target_w) * src_w / target_w).astype(np.int32)
    return image[row_idx][:, col_idx]


def _infer(net, chw_image):
    import ncnn
    with net.create_extractor() as ex:
        ex.input('in0', ncnn.Mat(chw_image).clone())
        _, out0 = ex.extract('out0')
        return np.array(out0)


def _parse_output(output: np.ndarray):
    """Reduce the YOLO-style output tensor to a single (monument_name, conf).

    Adapts to two common YOLO output layouts:
    - (N, 4 + C) where N = number of boxes and the last C columns are class
      logits / probabilities;
    - (N, 5 + C) where the 5th column is the objectness score.
    Returns the best (class index, score) pair mapped through CLASS_TO_MONUMENT.
    """
    if output.size == 0:
        return None, 0.0

    arr = output
    if arr.ndim == 3:
        arr = arr[0]
    if arr.ndim != 2:
        return None, 0.0

    cols = arr.shape[1]
    num_classes = len(CLASS_TO_MONUMENT)

    if cols == 4 + num_classes:
        class_scores = arr[:, 4:]
    elif cols == 5 + num_classes:
        objectness   = arr[:, 4:5]
        class_scores = arr[:, 5:] * objectness
    else:
        # Unknown layout -- assume all but first 4 columns are class scores
        class_scores = arr[:, 4:4 + num_classes]

    best_box_idx = int(np.argmax(class_scores.max(axis=1)))
    best_box     = class_scores[best_box_idx]
    best_cls_idx = int(np.argmax(best_box))
    best_score   = float(best_box[best_cls_idx])

    return CLASS_TO_MONUMENT.get(best_cls_idx), best_score
