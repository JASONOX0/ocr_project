# OCR 自训练项目学习记录

记录时间：2026-07-21  
项目主题：训练一个能识别数字、英文大小写、特殊字符、数学符号和俄文字符的 OCR 模型。

## 1. 最初任务

老师布置的任务是：上传一张图片，识别里面的字符，然后输出文本。

最初字符范围包括：

- 数字：`0-9`
- 英文字母：`A-Z`、`a-z`
- 特殊字符和数学符号：例如 `π`、`Σ`、`α`、`β`、`γ`、`Δ`、`≤`、`≥`、`≈`、`∞`、`∫`、`∂`、`√`、`×`、`÷`、`∈`、`∉`、`∩`、`∪`、`⊂`、`⊃`
- 后来又加入俄文大小写字符

一开始考虑过直接用现成 OCR，例如 EasyOCR、PaddleOCR、Tesseract，但因为现成 OCR 效果不好，所以决定自己训练模型。

## 2. 技术路线

我们没有一开始就做完整复杂 OCR，而是拆成两个阶段：

第一阶段：单字符识别

```text
输入一张只包含一个字符的图片 -> 输出它是什么字符
```

第二阶段：简单单行识别

```text
输入一张单行字符图片 -> 切割成单个字符 -> 逐个识别 -> 拼接成文本
```

这个路线更适合初学者，因为完整 OCR 还涉及文字区域检测、分行、字符粘连、上下标、复杂公式结构等问题。

## 3. 当前项目结构

Mac 上当前项目路径：

```text
/Users/shiqichen/Desktop/ocr_project
```

主要文件：

```text
chars.json                 字符表
generate_dataset.py        自动生成训练图片
model.py                   CNN 模型
train.py                   训练脚本
predict_one.py             单字符预测脚本
predict_line.py            简单单行预测脚本
requirements.txt           依赖列表
fonts/                     字体文件夹
dataset_202/               正式训练数据
dataset_test_202/          小测试数据
models/                    训练好的模型保存位置
```

## 4. 字符集变化

最初版本是 136 类：

- 数字 10 个
- 英文大小写 52 个
- 标点、特殊字符、数学符号若干

后来加入俄文后，字符表变成 202 类：

```text
数字：10
英文大小写：52
特殊/数学符号：74
俄文大写：33
俄文小写：33
总计：202 类
```

检查字符表的命令：

```bash
python - <<'PY'
import json
from pathlib import Path
chars = json.loads(Path("chars.json").read_text(encoding="utf-8"))["chars"]
print("classes:", len(chars))
print("duplicates:", len(chars) - len(set(chars)))
PY
```

正确结果应该是：

```text
classes: 202
duplicates: 0
```

## 5. 数据生成

因为没有现成训练数据，所以采用自动生成数据的方法。

`generate_dataset.py` 会做这些事：

- 读取 `chars.json`
- 给每个字符分配一个类别文件夹，例如 `class_000`、`class_094`
- 使用字体渲染字符
- 加入随机字号、位置、旋转、噪声
- 保存为 64×64 灰度图片
- 生成 `class_to_char.json` 和 `char_to_class.json`

小测试数据：

```bash
python generate_dataset.py --samples-per-class 5 --out dataset_test_202
```

正确数量：

```text
202 × 5 = 1010 张图片
```

正式训练数据：

```bash
python generate_dataset.py --samples-per-class 300 --out dataset_202
```

正确数量：

```text
202 × 300 = 60600 张图片
```

## 6. 字体问题

在实验室 Linux 服务器上生成图片时，第一次遇到错误：

```text
RuntimeError: No system fonts were found.
```

原因：最初脚本只搜索 Mac 字体路径，例如：

```text
/System/Library/Fonts
/Library/Fonts
```

服务器是 Linux，需要加入：

```python
Path("/usr/share/fonts"),
Path("/usr/local/share/fonts"),
Path.home() / ".fonts",
Path.home() / ".local/share/fonts",
```

后来又遇到 warning：

```text
WARNING: no font found for 'π'; it will use default font and may be poor.
```

原因：服务器已有字体不支持数学符号。

解决办法：

1. 在项目中创建 `fonts/` 文件夹
2. 下载 `NotoSansMath-Regular.ttf`
3. 让脚本优先搜索 `ROOT / "fonts"`
4. 在字体筛选关键词里加入 `noto`、`math`、`stix`、`dejavu`

最终 Mac 项目中已有：

```text
fonts/NotoSansMath-Regular.ttf
```

并确认它可以渲染数学符号和俄文。

## 7. 服务器训练资源问题

实验室服务器有两张 RTX 3090，但通过 `nvidia-smi` 查看时，两张 GPU 都有人在用。

当时状态大致是：

```text
GPU 0：显存接近占满，利用率较高
GPU 1：利用率 100%
```

结论：

- 不建议强行训练，避免影响别人
- 可以先做不占 GPU 的数据生成
- 训练时只用一张空闲 GPU，例如：

```bash
CUDA_VISIBLE_DEVICES=0 python train.py --dataset dataset_202 --epochs 8
```

或者：

```bash
CUDA_VISIBLE_DEVICES=1 python train.py --dataset dataset_202 --epochs 8
```

如果 GPU 一直满，可以改在 MacBook M3 16GB 上训练。

## 8. MacBook M3 训练环境

你的 Mac 是 MacBook M3，16GB 内存，可以跑这个项目。

推荐 conda 环境：

```bash
conda create -n ocr_project python=3.10 -y
conda activate ocr_project
python -m pip install --upgrade pip
python -m pip install Pillow numpy torch torchvision
```

检查 Apple 芯片加速：

```bash
python -c "import torch; print(torch.__version__); print('mps:', torch.backends.mps.is_available())"
```

如果输出：

```text
mps: True
```

说明可以使用 M3 的 MPS 加速。

## 9. 当前训练问题

你在 Mac 上正式训练时运行：

```bash
python train.py --dataset dataset_202 --epochs 8 --batch-size 64
```

输出：

```text
Device: mps
Classes: 202, images: 60600
epoch 01 | loss 5.3158 | train_acc 0.0047 | val_acc 0.0023
epoch 02 | loss 5.3091 | train_acc 0.0047 | val_acc 0.0023
...
epoch 08 | loss 5.3089 | train_acc 0.0051 | val_acc 0.0023
```

预测结果：

```bash
python predict_one.py dataset_202/class_094/00000.png
```

输出：

```text
result: Ъ
confidence: 0.0052
```

这说明模型基本没有学会。

关键判断：

```text
1 / 202 ≈ 0.00495
```

预测置信度 `0.0052` 接近随机猜。

同时：

```text
ln(202) ≈ 5.308
```

训练 loss 一直保持在 `5.308` 附近，也说明模型没有真正学习。

## 10. 排查过的问题

### 10.1 不是类别映射错误

检查模型保存文件：

```bash
python - <<'PY'
import torch
ckpt = torch.load("models/character_cnn.pt", map_location="cpu")
print("classes:", len(ckpt["class_names"]))
print("first:", ckpt["class_to_char"][ckpt["class_names"][0]])
print("class_094:", ckpt["class_to_char"].get("class_094"))
print("class_136:", ckpt["class_to_char"].get("class_136"))
PY
```

输出：

```text
classes: 202
first: 0
class_094: π
class_136: А
```

说明模型文件确实是 202 类，类别映射也正确。

### 10.2 不只是 MPS 的问题

强制 CPU 训练小数据：

```bash
python train.py --dataset dataset_test_202 --epochs 10 --batch-size 32 --device cpu --out models/cpu_test.pt
```

结果：

```text
epoch 01 | loss 5.6822 | train_acc 0.0000 | val_acc 0.0000
epoch 10 | loss 5.2628 | train_acc 0.0088 | val_acc 0.0000
```

CPU 也没有明显学起来。

注意：`dataset_test_202` 每类只有 5 张，不适合最终判断模型效果，但这个结果说明要优先改模型和训练设置。

## 11. 当前建议的修复方向

当前最可能的问题不是 epochs 太少，而是模型结构和训练设置不够稳。

建议先把 `model.py` 改成更容易学习的版本：

- 去掉 `BatchNorm`
- 去掉 `Dropout`
- 增加卷积层
- 先让模型能过拟合训练数据

推荐 `model.py`：

```python
import torch
from torch import nn


class SmallOCRCNN(nn.Module):
    def __init__(self, num_classes: int):
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv2d(1, 32, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Conv2d(32, 32, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),

            nn.Conv2d(32, 64, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Conv2d(64, 64, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),

            nn.Conv2d(64, 128, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.Conv2d(128, 128, kernel_size=3, padding=1),
            nn.ReLU(),
            nn.MaxPool2d(2),
        )
        self.classifier = nn.Sequential(
            nn.Flatten(),
            nn.Linear(128 * 8 * 8, 512),
            nn.ReLU(),
            nn.Linear(512, num_classes),
        )

    def forward(self, x):
        return self.classifier(self.features(x))
```

## 12. 下一步操作建议

### 第一步：替换 `model.py`

用上面更稳的模型替换当前 `model.py`。

### 第二步：用正式数据跑 3 轮观察趋势

```bash
python train.py --dataset dataset_202 --epochs 3 --batch-size 32 --device cpu --out models/debug_cpu.pt
```

重点看：

```text
loss 是否明显下降
train_acc 是否从 0.005 往上升
```

如果出现类似：

```text
epoch 01 | loss 5.x | train_acc 0.01
epoch 02 | loss 4.x | train_acc 0.10
epoch 03 | loss 3.x | train_acc 0.30
```

说明模型开始学习了。

### 第三步：正式训练

如果 CPU 测试有上涨，再试 MPS：

```bash
python train.py --dataset dataset_202 --epochs 10 --batch-size 64 --device mps --out models/character_cnn.pt
```

如果 MPS 不稳定，就用 CPU：

```bash
python train.py --dataset dataset_202 --epochs 10 --batch-size 32 --device cpu --out models/character_cnn.pt
```

### 第四步：测试训练集样本

```bash
python predict_one.py dataset_202/class_094/00000.png
python predict_one.py dataset_202/class_136/00000.png
```

预期：

- `class_094` 应该输出 `π`
- `class_136` 应该输出 `А`
- confidence 不应该再接近 `0.005`

## 13. 已实现的功能

目前项目已经实现：

- 自定义字符集
- 支持 202 类字符
- 自动生成字符训练图片
- 支持数学符号字体
- 支持俄文字符
- CNN 模型结构
- 训练脚本
- 单字符预测脚本
- 简单单行字符预测脚本
- 支持 Mac MPS / CPU / CUDA 设备选择

## 14. 仍待解决的问题

当前主要问题：

```text
模型训练没有收敛，准确率接近随机猜
```

下一步重点不是增加字符、也不是做网页，而是先完成：

```text
让模型在 dataset_202 上真正学起来
```

等单字符训练准确率正常后，再继续：

- 测试真实单字符图片
- 改进 `predict_line.py` 的字符切割
- 做上传图片网页
- 处理多行文本
- 处理复杂公式和字符粘连

## 15. 重要提醒

俄文加入后，会出现一些天然难区分的字符：

```text
英文 A 和俄文 А
英文 B 和俄文 В
英文 C 和俄文 С
英文 E 和俄文 Е
英文 H 和俄文 Н
英文 O 和俄文 О
英文 P 和俄文 Р
英文 X 和俄文 Х
```

这些字符外形几乎一样，单字符模型很难仅凭图像判断它到底属于英文还是俄文。

这不是代码错误，而是 OCR 任务本身的歧义。后期可能需要：

- 根据上下文判断语言
- 或者在课程项目里说明“外形完全一致的跨语言字符存在不可区分性”
- 或者把外形相同字符合并成同一类

当前阶段先解决模型能否学习的问题。

## 16. 多字符识别与 PDF 字符过滤

当前新增了几个入口：

### 识别一张单字符图片

```bash
python predict_one.py testphoto/1.png --model models/character_cnn.pt --verbose
```

### 识别一张横排多字符图片

```bash
python predict_line.py testphoto/2.png --model models/character_cnn.pt --verbose
```

如果想检查到底是“切割错了”还是“模型认错了”，保存切割结果：

```bash
python predict_line.py testphoto/2.png --debug-dir debug_line_test --verbose
```

### 限定候选字符范围

如果某个场景只可能出现英文小写和简单运算符，可以用 `--allowed` 降低离谱误判：

```bash
python predict_line.py testphoto/2.png --allowed "abcdefghijklmnopqrstuvwxyz=+-*/" --verbose
```

注意：如果加了白名单后置信度仍然很低，说明模型本身对这类字体/分辨率不熟，需要补充训练数据，而不是继续调分割参数。

### 批量识别已经切好的单字符图片

```bash
python predict_batch.py debug_line_test
python predict_batch.py debug_line_test --join
```

### PDF 文字层中只提取 chars.json 的字符

如果 PDF 本身带文字层，优先用：

```bash
python pdf_extract_chars.py input.pdf --out output/pdf_chars.csv
python pdf_extract_chars.py input.pdf --join
```

这个脚本不会把 PDF 里的线条、色块、小碎片都切成图片，而是直接读取 PDF 文字层，再只保留 `chars.json` 里的字符。

如果 PDF 是扫描件，或者文字被转成了矢量路径，就需要先把页面渲染成图片，再走 `predict_line.py` 或后续专门的页面 OCR 流程。

## 17. 当前观察到的新问题

`testphoto/2.png` 这类低分辨率斜体公式图片，分割已经能切出 4 个候选字符，但模型仍会把 `s`、`v`、`t` 误判成特殊符号或俄文。

这说明下一步重点是训练数据增强：

- 加入更多斜体字体
- 加入更低分辨率、更模糊的训练样本
- 让训练样本模拟横排图片切割后的紧凑字符
- 对外形完全相同的英文/俄文字符做合并或上下文判断
