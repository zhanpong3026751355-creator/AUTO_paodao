# AUTO_paodao

> 基于计算机视觉的《三角洲行动》自动化辅助工具集：小地图定位 + A* 路径规划 + ONNX 目标检测 + 自动撤离。

![Python](https://img.shields.io/badge/Python-3.10--3.12-blue)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-lightgrey)
![License](https://img.shields.io/badge/License-MIT-green)

---

## 简介

AUTO_paodao 是一套运行在 Windows 桌面端的游戏自动化工具，通过屏幕采集、模板匹配、特征点配准、深度学习推理与路径规划，实现“跑刀”流程的自动执行：

- 从小地图实时反推玩家在大地图上的坐标与朝向；
- 基于 A* 的路线规划与自动前进、转向、避障；
- 基于 ONNX 模型的目标检测与自动瞄准、开火；
- 血量数字 OCR 与低血量自动自救；
- 撤离点识别、战利品选择、部门任务与物品出售等流程自动化。

所有规则参数集中在 [`auto_paodao/config.py`](auto_paodao/config.py) 中，可按需调整。

> 本项目仅供计算机视觉、自动化控制与逆向分析等技术学习交流使用。

---

## 功能特性

| 模块 | 说明 |
| --- | --- |
| 一键总控 | `auto_paodao/ui/main_window.py` 提供 CustomTkinter 图形界面，统一启停各子流程、预览识别结果、管理账号 |
| 完整循环 | `auto_paodao/flows/auto_flow.py` 编排“选图 → 战斗 → 撤离 → 结算”的完整跑刀循环，支持超时与重试 |
| 自动选图 | `auto_paodao/flows/auto_pick.py` 识别出生点模板，自动选择目标区域与路线 |
| 自动寻路 | 小地图圆形遮罩 + SIFT/FLANN 单应估计 + SuperPoint ONNX 匹配，结合 A* 路线与 ORCA 局部避障 |
| 自动战斗 | `auto_paodao/runtime/combat.py` 基于 `models/combat_320.onnx` 目标检测，实现平滑瞄准、开火节奏控制、目标记忆与预测 |
| 自动撤离 | `auto_paodao/flows/auto_exit.py` 识别撤离 UI，完成撤离交互与结算确认 |
| 部门任务 | `auto_paodao/flows/department.py` 自动完成部门任务流程 |
| 物品出售 | `auto_paodao/flows/item_sale.py` 自动上架/出售仓库物品 |
| Steam 登录 | `auto_paodao/flows/steam_login.py` 辅助完成 Steam 账号登录 |
| 被控客户端 | `auto_paodao/flows/remote_client.py` 远程控制端，配合主控端下发指令 |
| 血量自救 | `auto_paodao/vision/ocr.py` 识别血量数字，低于阈值自动触发自救按键 |

技术栈：OpenCV（SIFT / 模板匹配 / 单应矩阵）、ONNX Runtime（CPU / DirectML / CUDA）、PaddleOCR、A* 寻路、RVO2/ORCA 避障、Win32 窗口与输入控制。

---

## 项目结构

```text
AUTO_paodao/
├── main.py                          # 图形界面启动入口
├── auto_paodao/
│   ├── __init__.py
│   ├── __main__.py                  # python -m auto_paodao
│   ├── paths.py                     # 源码 / PyInstaller 路径统一解析
│   ├── config.py                    # 全局参数配置
│   ├── ui/
│   │   └── main_window.py           # CustomTkinter 总控界面
│   ├── flows/
│   │   ├── auto_flow.py             # 完整循环编排
│   │   ├── auto_pick.py             # 单次选图
│   │   ├── auto_run.py              # 单次自动战斗
│   │   ├── auto_exit.py             # 自动撤离
│   │   ├── department.py            # 部门任务
│   │   ├── item_sale.py             # 物品上架 / 出售
│   │   ├── steam_login.py           # Steam 登录辅助
│   │   └── remote_client.py         # 被控客户端
│   ├── vision/
│   │   ├── capture.py               # 屏幕采集
│   │   ├── image_processing.py      # 小地图定位 / SIFT 匹配 / A*
│   │   ├── superpoint.py            # SuperPoint ONNX 特征匹配
│   │   ├── infer.py                 # ONNX 推理封装
│   │   ├── yolo.py                  # ONNX 目标检测
│   │   ├── yolo_legacy.py           # 旧版检测实现（保留对比）
│   │   ├── ocr.py                   # 血量数字 OCR
│   │   └── image_io.py              # Unicode 路径安全的图像读写
│   ├── control/
│   │   ├── windows.py               # Win32 窗口 / 输入操作 / ORCA
│   │   ├── window.py                # 窗口自动化
│   │   └── mouse.py                 # 鼠标底层控制
│   └── runtime/
│       ├── support.py               # 运行时公共组件
│       ├── combat.py                # 战斗运行时（瞄准 / 开火）
│       ├── direction.py             # 朝向计算
│       └── direction_tool.py        # 朝向模板工具
├── assets/
│   ├── templates/                   # UI / 地图模板图片
│   ├── spawn_templates/             # 出生点模板
│   ├── point_templates/             # 左右目标点模板
│   └── route_templates/             # 路线模板
├── data/
│   └── delta_directions.txt         # 朝向特征数据
├── models/
│   ├── combat_320.onnx              # 战斗目标检测模型
│   ├── superpoint.onnx
│   └── superpoint_lightglue.onnx
├── tools/
│   ├── astar/                       # A* 寻路组件
│   └── inspect_onnx_model.py        # ONNX 模型信息查看工具
├── packaging/
│   ├── auto_flow.spec               # 主流程打包配置
│   └── remote_client.spec           # 被控端打包配置
├── tests/
│   ├── test_structure.py
│   ├── test_paths.py
│   ├── test_imports.py
│   └── smoke_runtime.py             # 模型 / 模板 / A* 运行时冒烟检查
├── accounts.example.txt
├── requirements.txt
├── LICENSE
└── README.md
```

---

## 环境要求

- Windows 10 / 11（依赖 Win32 API 与窗口句柄）
- Python 3.10 ~ 3.12
- 游戏以窗口化 / 无边框窗口模式运行，分辨率与模板素材匹配
- 建议使用独立虚拟环境

## 安装

```powershell
git clone https://github.com/<your-name>/AUTO_paodao.git
cd AUTO_paodao

python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install -U pip
python -m pip install -r requirements.txt
```

如需 DirectML 加速（`AUTO_COMBAT_INFER_MODE = "dml"`）：

```powershell
python -m pip uninstall onnxruntime
python -m pip install onnxruntime-directml
```

## 配置

1. 复制账号配置模板并填写：

   ```powershell
   Copy-Item accounts.example.txt accounts.txt
   ```

2. 按需修改 [`auto_paodao/config.py`](auto_paodao/config.py)：
   - 窗口识别：`GAME_WINDOW_TITLE_EXACT`、`GAME_PROCESS_NAME_KEYWORDS`
   - 小地图区域：`MINIMAP_RELATIVE_RECT`、圆形遮罩参数
   - 寻路参数：`ASTAR_*`、`AUTONAV_*`
   - 战斗参数：`AUTO_COMBAT_*`
   - 血量自救：`BLOOD_*`

## 使用

启动图形界面（两种方式等价）：

```powershell
python main.py
python -m auto_paodao
```

单独运行各流程：

```powershell
python -m auto_paodao.flows.auto_flow     # 完整循环
python -m auto_paodao.flows.auto_pick     # 单次选图
python -m auto_paodao.flows.auto_run      # 单次自动战斗
python -m auto_paodao.flows.auto_exit     # 自动撤离
python -m auto_paodao.flows.department    # 部门任务
python -m auto_paodao.flows.item_sale     # 物品出售
python -m auto_paodao.flows.steam_login   # Steam 登录
python -m auto_paodao.flows.remote_client # 被控客户端
```

> 所有命令均在仓库根目录执行，模块通过 `auto_paodao.paths` 解析资源路径，不依赖当前工作目录的层级。

## 测试

```powershell
# 结构与路径单元测试
python -m unittest discover -s tests -t .

# 运行时冒烟检查（加载 ONNX 模型、模板图片、A* 组件）
python tests/smoke_runtime.py
```

## 打包

```powershell
pyinstaller packaging/auto_flow.spec
pyinstaller packaging/remote_client.spec
```

生成的程序位于 `dist/`，资源目录 `assets/`、`data/`、`models/`、`tools/` 会随包内置。

---

## 说明与限制

- 所有源码、资源、工具与打包配置均已统一为英文 snake_case 命名；运行时产物统一写入 `runtime_data/`。
- 项目路径包含中文时，OpenCV 原生 `imread/imwrite` 会失败，因此统一通过 `auto_paodao/vision/image_io.py` 做 Unicode 安全读写。
- 模型体积较大（`models/` 约 90 MB），克隆仓库时请耐心等待。
- `build/`、`dist/`、`__pycache__/`、`runtime_data/`、`ghub/` 等构建产物与第三方二进制不纳入版本管理，详见 `.gitignore`。
- 识别阈值与游戏版本、分辨率、画面设置强相关，更新游戏后可能需要重新采集模板与调整参数。

## 免责声明

本项目仅用于学习计算机视觉、自动化控制、模型推理与软件逆向等技术，请勿用于破坏游戏公平性或违反相关服务条款的场景。使用者应自行承担因使用本项目产生的一切后果，作者不对任何账号封禁、数据损失或其他直接或间接损失负责。

## 许可证

本项目基于 [MIT License](LICENSE) 开源。
