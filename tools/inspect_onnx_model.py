"""Print the input/output signature of the SuperPoint ONNX model."""

import os

import onnxruntime as ort

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODEL_PATH = os.path.join(PROJECT_ROOT, "models", "superpoint.onnx")

sess = ort.InferenceSession(MODEL_PATH, providers=["CPUExecutionProvider"])

print("INPUTS:")
for x in sess.get_inputs():
    print(" ", x.name, x.shape, x.type)

print("OUTPUTS:")
for x in sess.get_outputs():
    print(" ", x.name, x.shape, x.type)
