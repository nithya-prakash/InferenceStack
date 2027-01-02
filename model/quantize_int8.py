"""INT8 version of the PaDiM model for the C++ engine: quantize, set the threshold again, evaluate, compare.

Quantizes the ResNet18 convolutions of artifacts/padim_bottle.onnx with ONNX Runtime's static quantization:
QDQ format, INT8 weights (one scale per output channel), INT8 activations, percentile calibration. Stays float32:
the first convolution, which sees the raw image, and the scoring after the backbone, which squares distances
against an inverse covariance, where 8-bit rounding would grow.

These settings were chosen, before the test split was scored with them, as the ones whose scores agree best with
float32 on the 42 held-out good images (largest relative difference 8.8%, against 27.8% for the default MinMax
calibration); the threshold is the highest of those scores, so that worst case is what moves it.

Calibration uses the 167 good training images the float model was fitted on. The threshold is then set the way
build_model.py sets it: the highest INT8 score on the same 42 held-out good training images. The official test
split (83 images) is scored once, for the report only; nothing is chosen with it.

Needs data/mvtec/bottle (gitignored) and onnx, onnxruntime, pillow, scikit-learn (model/requirements.txt); no torch.
Outputs (committed): artifacts_int8/padim_bottle.onnx, artifacts_int8/model_meta.json, test_data/reference_int8.json
Run: .venv/bin/python model/quantize_int8.py
"""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
import numpy as np
import onnx
import onnxruntime as ort
from onnxruntime.quantization import (
    CalibrationDataReader,
    CalibrationMethod,
    QuantFormat,
    QuantType,
    quantize_static,
)
from onnxruntime.quantization.shape_inference import quant_pre_process
from PIL import Image
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).parent))
from prepare_image import decode_serving, prepare, to_png_bytes

HERE = Path(__file__).resolve().parent
BOTTLE = HERE.parent / "data/mvtec/bottle"
FP32_ONNX, FP32_META = HERE / "artifacts/padim_bottle.onnx", HERE / "artifacts/model_meta.json"
ONNX, META, REF = (HERE / "artifacts_int8/padim_bottle.onnx", HERE / "artifacts_int8/model_meta.json",
                   HERE / "test_data/reference_int8.json")
VERSION = "padim-bottle-v1-int8"
SEED, N_VAL = 42, 42  # the split build_model.py used
# 8-bit kernels round differently on different CPUs. Against these arm64 values, emulated x86_64 (no AVX2) gave real-image
# scores up to 1.2% apart and one synthetic heatmap up to 2.4% apart (same 83 decisions), while float32 stays within 1e-6.
# So the INT8 reference allows 5%, about twice the largest measured gap.
RTOL, ATOL = 5e-2, 5e-2


def load(paths):  # through the exact serving path: prepare -> PNG bytes -> decode
    return np.concatenate([decode_serving(to_png_bytes(prepare(Image.open(p)))) for p in paths])


class Images(CalibrationDataReader):
    def __init__(self, x):
        self.batches = iter([x[i:i + 1] for i in range(len(x))])

    def get_next(self):
        x = next(self.batches, None)
        return None if x is None else {"image": x}


def scores(path, x):  # one image per call, as the engine serves them
    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    return np.concatenate([sess.run(["score"], {"image": x[i:i + 1]})[0] for i in range(len(x))])


def rates(pred, y):
    return float(pred[y == 1].mean()), float(pred[y == 0].mean())


def main():
    fp32_meta = json.loads(FP32_META.read_text())
    train = sorted((BOTTLE / "train/good").glob("*.png"))
    perm = np.random.default_rng(SEED).permutation(len(train))
    val_p, fit_p = [train[i] for i in perm[:N_VAL]], [train[i] for i in perm[N_VAL:]]
    test_p = [(p, int(d.name != "good")) for d in sorted((BOTTLE / "test").iterdir()) for p in sorted(d.glob("*.png"))]
    X_fit, X_val = load(fit_p), load(val_p)
    X_test, y = load([p for p, _ in test_p]), np.array([y for _, y in test_p])

    # Same split and preprocessing as the float model: its threshold must come out again.
    f_val = scores(FP32_ONNX, X_val)
    assert np.isclose(f_val.max(), fp32_meta["threshold"], rtol=1e-4), (f_val.max(), fp32_meta["threshold"])

    ONNX.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        pre = Path(tmp) / "preprocessed.onnx"
        # Shape inference + graph clean-up, as ORT recommends. The shapes are fixed except the batch, so ONNX's
        # own shape inference is enough (the symbolic one would add sympy).
        quant_pre_process(str(FP32_ONNX), str(pre), skip_symbolic_shape=True)
        convs = [n.name for n in onnx.load(str(pre)).graph.node if n.op_type == "Conv"]
        quantize_static(str(pre), str(ONNX), Images(X_fit), quant_format=QuantFormat.QDQ,
                        activation_type=QuantType.QInt8, weight_type=QuantType.QInt8, per_channel=True,
                        op_types_to_quantize=["Conv"], nodes_to_exclude=convs[:1],
                        calibrate_method=CalibrationMethod.Percentile)  # 99.999th percentile of each activation

    q_val = scores(ONNX, X_val)
    thr = float(q_val.max())  # calibration: max INT8 score on the held-out GOOD training images
    f_test, q_test = scores(FP32_ONNX, X_test), scores(ONNX, X_test)
    f_pred, q_pred = f_test > fp32_meta["threshold"], q_test > thr
    rel = np.abs(q_test - f_test) / np.abs(f_test)
    tpr, fpr = rates(q_pred, y)
    f_tpr, f_fpr = rates(f_pred, y)
    metrics = {"image_auroc_onnx": float(roc_auc_score(y, q_test)), "tpr_at_threshold": tpr, "fpr_at_threshold": fpr,
               "test_images": len(y), "test_defective": int(y.sum())}
    compared = {
        "float32_image_auroc": float(roc_auc_score(y, f_test)), "float32_tpr": f_tpr, "float32_fpr": f_fpr,
        "float32_threshold": fp32_meta["threshold"],
        "test_decisions_changed": int((f_pred != q_pred).sum()),
        "test_score_relative_diff_median": float(np.median(rel)), "test_score_relative_diff_max": float(rel.max()),
        "calibration_score_relative_diff_max": float((np.abs(q_val - f_val) / np.abs(f_val)).max()),
        "onnx_mb_float32": round(FP32_ONNX.stat().st_size / 1e6, 2), "onnx_mb_int8": round(ONNX.stat().st_size / 1e6, 2),
    }
    print(json.dumps({"int8": metrics, "compared_with_float32": compared}, indent=1))

    cases = []
    sess = ort.InferenceSession(str(ONNX), providers=["CPUExecutionProvider"])
    for png in sorted((HERE / "test_data/png").glob("*.png")):
        score, heat = sess.run(None, {"image": decode_serving(png.read_bytes())})
        cases.append({"file": f"png/{png.name}", "score": float(score[0]), "heatmap": heat[0].tolist()})
    sha = hashlib.sha256(ONNX.read_bytes()).hexdigest()
    REF.write_text(json.dumps({"model_version": VERSION, "onnx_sha256": sha, "rtol": RTOL, "atol": ATOL,
                               "note": f"expected values from onnxruntime {ort.__version__} (Python) on decode_serving(PNG)",
                               "cases": cases}))
    META.write_text(json.dumps({
        "model_version": VERSION, "onnx_sha256": sha, "category": "bottle", "threshold": thr,
        "input": fp32_meta["input"], "output": fp32_meta["output"],
        "quantization": {"tool": f"onnxruntime {ort.__version__} quantize_static", "format": "QDQ",
                         "weights": "int8, per output channel", "activations": "int8",
                         "calibration": "Percentile 99.999", "calibration_images": len(fit_p),
                         "quantized_ops": ["Conv"], "float32_ops": [convs[0], "everything after the backbone"],
                         "quantized_convs": f"{len(convs) - 1} of {len(convs)}",
                         "float32_source": {"model_version": fp32_meta["model_version"],
                                            "onnx_sha256": fp32_meta["onnx_sha256"]}},
        "split": {"seed": SEED, "fit_and_calibration_good": len(fit_p), "threshold_good": len(val_p),
                  "test": "official MVTec test split"},
        "metrics_official_test_split": metrics, "compared_with_float32": compared,
        "license": fp32_meta["license"]}, indent=1))
    print("threshold", thr)


if __name__ == "__main__":
    main()
