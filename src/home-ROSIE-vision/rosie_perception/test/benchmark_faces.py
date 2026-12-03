import gc, json, time
import numpy as np
import onnxruntime as ort
from insightface.app import FaceAnalysis
for threads in (0, 1, 2, 4):
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    if threads:
        options.add_session_config_entry('session.intra_op.allow_spinning', '0')
        options.add_session_config_entry('session.inter_op.allow_spinning', '0')
    started = time.perf_counter()
    app = FaceAnalysis(name='buffalo_s', allowed_modules=['detection', 'recognition'], providers=['CPUExecutionProvider'], sess_options=options)
    app.prepare(ctx_id=-1, det_size=(320,320))
    load = time.perf_counter() - started
    detection, embedding = [], []
    crop = np.zeros((160,120,3),np.uint8)
    aligned = np.zeros((112,112,3),np.uint8)
    for i in range(10):
        start = time.perf_counter(); app.det_model.detect(crop)
        middle = time.perf_counter(); app.models['recognition'].get_feat(aligned)
        end = time.perf_counter()
        if i >= 2:
            detection.append((middle-start)*1000); embedding.append((end-middle)*1000)
    print(json.dumps(dict(threads=threads, load_s=round(load,3), detection_ms=round(float(np.median(detection)),2), embedding_ms=round(float(np.median(embedding)),2))),flush=True)
    del app
    gc.collect()
