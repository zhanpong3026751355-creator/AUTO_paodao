import onnxruntime as ort

model_path = r"./models/superpoint.onnx"

sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])

print("INPUTS:")
for x in sess.get_inputs():
    print(" ", x.name, x.shape, x.type)

print("OUTPUTS:")
for x in sess.get_outputs():
    print(" ", x.name, x.shape, x.type)