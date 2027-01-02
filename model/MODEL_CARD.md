# Model card: padim-bottle-v1

**Task:** image-level anomaly detection (good vs defective) for MVTec AD `bottle`. One category only.
**Method:** PaDiM-style (Defard et al., 2020). Frozen ImageNet ResNet18 (torchvision `IMAGENET1K_V1`) → layer2 + upsampled layer3
(384 ch, 28×28) → 64 randomly chosen channels (seed 0) → per-position Gaussian (mean, regularized covariance, eps 0.01) fitted on good images.
Score = max over positions of Mahalanobis distance. The fitted statistics are constants inside the ONNX graph (24 MB).

## Contract
- Input `image`: float32 `[batch,3,224,224]` NCHW, **raw pixel values 0..255, RGB**. Dynamic batch.
- Output `score` float32 `[batch]` (higher = more anomalous), `heatmap` float32 `[batch,28,28]`.
- `is_anomalous = score > threshold`; threshold is in `artifacts/model_meta.json` (not in the graph).

## Preprocessing ownership (no duplicated transforms)
| Step | Owner |
|---|---|
| Convert to RGB, resize 256×256 (PIL bilinear), center-crop 224, save PNG | Python client utility `prepare_image.py` |
| Validate PNG is 224×224 RGB, decode, HWC uint8 → CHW float32 (no scaling) | serving engine (C++, Phase 1) |
| `/255`, ImageNet mean/std normalization, everything after | inside the ONNX graph |
The engine never resizes (Pillow vs C++ resizers differ in pixels). PNG is lossless, so decoding is exact.

## Data, calibration, evaluation
- Fit: 167 good train images. Threshold: max score over 42 held-out good train images (seed 42) = see `model_meta.json`.
- Final evaluation on the official test split (63 defective, 20 good), used once, not for tuning: image AUROC 0.9873, TPR 0.889, FPR 0.000 at the threshold.
- Parity tests (`test_parity.py`) prove ONNX == PyTorch; they say nothing about accuracy.

## INT8 variant: padim-bottle-v1-int8
`quantize_int8.py` makes `artifacts_int8/` with ONNX Runtime static quantization (QDQ, no retraining). Same contract, own threshold.
- INT8: 14 of the 15 ResNet18 convolutions (weights per output channel, activations per tensor), calibrated on the 167 fit images
  (99.999th percentile). Float32: the first convolution and everything after the backbone (the Mahalanobis step squares its inputs).
- These settings agreed best with float32 on the 42 threshold images (largest score gap 8.8%, against 27.8% for plain MinMax); the test
  split was scored only afterwards. Threshold: the max INT8 score on those 42 images, 18.26 (float32: 18.30).
- Official test split: AUROC 0.9897, TPR 0.873, FPR 0.000; 1 of 83 decisions differs from float32. File 15.9 MB (float32 24.2 MB).
- Not bit-identical across CPUs: emulated x86_64 (no AVX2) and arm64 scores differed by up to 1.2% on real images and 2.4% in one synthetic
  heatmap, with the same 83 decisions (float32: within 1e-6). So the INT8 reference allows 5% (`reference_int8.json`). The C++ engine on
  Linux arm64 gives exactly the Python scores. Re-running `quantize_int8.py` rebuilds a byte-identical file.

## Limitations
One category, small test set (83 images; the threshold depends on 42 samples), clean lab images, CPU only, no heatmap blur,
no robustness testing. Not suitable for real inspection decisions.

## License and attribution
Dataset: MVTec AD, © MVTec Software GmbH, **CC BY-NC-SA 4.0** (non-commercial, attribution, share-alike).
Bergmann et al., "MVTec AD – A Comprehensive Real-World Dataset for Unsupervised Anomaly Detection", CVPR 2019.
The statistics in the ONNX file are derived from that data, so the model artifact is for **non-commercial use** under the same license.
The dataset itself is not in this repo; committed test images are synthetic. The ResNet18 ImageNet weights (torchvision `IMAGENET1K_V1`) are downloaded when the model is built and embedded in the ONNX file; torchvision's code is BSD-licensed, but its metadata states no license for the weights and the ImageNet data has its own terms. These terms have not been verified here; review them before any use beyond personal or portfolio purposes.

## Reproduce
`python model/build_model.py` (needs `data/mvtec/bottle`), then `python model/test_parity.py` (needs only the committed files).
INT8: `python model/quantize_int8.py` (needs the float32 model and `data/mvtec/bottle`), then `MODEL_VARIANT=int8 python model/test_parity.py`.
Pinned versions: `model/requirements.txt`.
