"""Turns Google's selfie segmenter (.tflite) into the .onnx file the app uses: python3 tools/convert_model.py IN.tflite OUT.onnx
Needs: pip install tflite onnx numpy. The weights are copied as they are; only the file format changes.
Original: https://storage.googleapis.com/mediapipe-models/image_segmenter/selfie_segmenter/float16/latest/selfie_segmenter.tflite"""
import struct
import sys

import numpy as np
import onnx
import tflite
from onnx import TensorProto, helper, numpy_helper

TYPES = {0: np.float32, 1: np.float16, 2: np.int32}
NAMES = {v: k for k, v in vars(tflite.BuiltinOperator).items() if isinstance(v, int)}
model = tflite.Model.GetRootAsModel(open(sys.argv[1], "rb").read(), 0)
g = model.Subgraphs(0)
nodes, consts, alias = [], {}, {}


def shape(i):
    return [int(x) for x in g.Tensors(i).ShapeAsNumpy()]


def value(i):
    i = alias.get(i, i)
    t = g.Tensors(i)
    b = model.Buffers(t.Buffer())
    return np.frombuffer(b.DataAsNumpy().tobytes(), TYPES[t.Type()]).reshape(shape(i)) if b.DataLength() else None


def ref(i, turn=None):
    """The name of a tensor. Constants are stored, in the axis order ONNX wants."""
    v = value(i)
    if v is None:
        return f"t{i}"
    v = v.astype(np.float32) if v.dtype == np.float16 else v
    turn = turn or ((0, 3, 1, 2) if v.ndim == 4 else None)
    consts[f"c{i}"] = v.transpose(turn) if turn else v
    return f"c{i}"


def pads(same, size, k, s, d=(1, 1)):
    if not same:
        return [0, 0, 0, 0]
    t = [max((-(-n // st) - 1) * st + (kk - 1) * dd + 1 - n, 0) for n, kk, st, dd in zip(size, k, s, d)]
    return [t[0] // 2, t[1] // 2, t[0] - t[0] // 2, t[1] - t[1] // 2]


def add(op, ins, out, **kw):
    nodes.append(helper.make_node(op, ins, [out], **kw))


def options(op, cls):
    o = cls()
    t = op.BuiltinOptions()
    o.Init(t.Bytes, t.Pos)
    return o


def fused(o, out):
    a = o.FusedActivationFunction()
    if a == 0:
        return out, lambda: None
    if a not in (1, 3):
        sys.exit(f"Unknown activation {a}")
    raw = out + "_raw"
    if a == 1:
        return raw, lambda: add("Relu", [raw], out)
    consts.update(lo=np.float32(0), hi=np.float32(6))
    return raw, lambda: add("Clip", [raw, "lo", "hi"], out)


for n in range(g.OperatorsLength()):
    op = g.Operators(n)
    code = model.OperatorCodes(op.OpcodeIndex())
    name = NAMES[max(code.BuiltinCode(), code.DeprecatedBuiltinCode())]
    i, o = [int(x) for x in op.InputsAsNumpy()], int(op.Outputs(0))
    out = f"t{o}"
    if name == "DEQUANTIZE":
        alias[o] = i[0]
    elif name in ("CONV_2D", "DEPTHWISE_CONV_2D"):
        deep = name != "CONV_2D"
        p = options(op, tflite.DepthwiseConv2DOptions if deep else tflite.Conv2DOptions)
        k, s = shape(i[1])[1:3], (p.StrideH(), p.StrideW())
        d = (p.DilationHFactor(), p.DilationWFactor())
        raw, end = fused(p, out)
        add("Conv", [ref(i[0]), ref(i[1], (3, 0, 1, 2) if deep else None), ref(i[2])], raw, strides=s, dilations=d, kernel_shape=k,
            group=shape(i[1])[3] if deep else 1, pads=pads(p.Padding() == 0, shape(i[0])[1:3], k, s, d))
        end()
    elif name == "CUSTOM":  # Convolution2DTransposeBias: padding, stride width, stride height
        same, sw, sh = struct.unpack("<3i", op.CustomOptionsAsNumpy().tobytes())
        k = shape(i[1])[1:3]
        if k != [sh, sw]:
            sys.exit("This upscaling step has an unexpected shape.")
        add("ConvTranspose", [ref(i[0]), ref(i[1], (3, 0, 1, 2)), ref(i[2])], out, strides=(sh, sw), kernel_shape=k)
    elif name == "AVERAGE_POOL_2D":
        p = options(op, tflite.Pool2DOptions)
        k, s = (p.FilterHeight(), p.FilterWidth()), (p.StrideH(), p.StrideW())
        add("AveragePool", [ref(i[0])], out, kernel_shape=k, strides=s, pads=pads(p.Padding() == 0, shape(i[0])[1:3], k, s))
    elif name == "MEAN":
        if sorted(int(x) % 4 for x in value(i[1]).ravel()) != [1, 2]:
            sys.exit("This averaging step has an unexpected shape.")
        add("GlobalAveragePool", [ref(i[0])], out)
    elif name == "RESIZE_BILINEAR":
        p = options(op, tflite.ResizeBilinearOptions)
        mode = "align_corners" if p.AlignCorners() else "half_pixel" if p.HalfPixelCenters() else "asymmetric"
        a, b = shape(i[0]), shape(o)
        consts[f"size{o}"] = np.array([a[0], a[3], b[1], b[2]], np.int64)
        add("Resize", [ref(i[0]), "", "", f"size{o}"], out, mode="linear", coordinate_transformation_mode=mode)
    elif name in ("ADD", "MUL"):
        raw, end = fused(options(op, tflite.AddOptions if name == "ADD" else tflite.MulOptions), out)
        ins = [ref(x) for x in i]
        for x in ins:  # one number per channel: line it up with the channels
            if x in consts and consts[x].ndim == 1 and consts[x].size > 1:
                consts[x] = consts[x].reshape(1, -1, 1, 1)
        add(name.capitalize(), ins, raw)
        end()
    else:
        add({"HARD_SWISH": "HardSwish", "RELU": "Relu", "LOGISTIC": "Sigmoid"}[name], [ref(i[0])], out)

i, o = int(g.Inputs(0)), int(g.Outputs(0))
info = [helper.make_tensor_value_info(f"t{t}", TensorProto.FLOAT, [shape(t)[k] for k in (0, 3, 1, 2)]) for t in (i, o)]
graph = helper.make_graph(nodes, "person", info[:1], info[1:], [numpy_helper.from_array(np.asarray(v), k) for k, v in consts.items()])
m = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=8, producer_name="phone-studio",
                      doc_string="Google MediaPipe selfie segmenter, Apache License 2.0, converted from .tflite")
onnx.checker.check_model(m, full_check=True)
onnx.save(m, sys.argv[2])
