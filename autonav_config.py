# -*- coding: utf-8 -*-
import os

def _resolve_existing_path(*candidates):
    base_dir = os.path.dirname(os.path.abspath(__file__))
    for candidate in candidates:
        if not candidate:
            continue
        candidate = str(candidate)
        path = candidate if os.path.isabs(candidate) else os.path.join(base_dir, candidate)
        if os.path.exists(path):
            return path
    return None

# 游戏窗口识别参数
GAME_WINDOW_TITLE_EXACT = "\u4e09\u89d2\u6d32\u884c\u52a8"  # 游戏窗口标题精确匹配值
GAME_WINDOW_CLASS_EXACT = "UnrealWindow"  # 游戏窗口类名精确匹配值
GAME_PROCESS_NAME_KEYWORDS = [
    "deltaforceclient-win64-shipping.exe",
    "deltaforceclient-win64-shipping",
]  # 游戏进程名关键字，窗口标题不稳定时用于辅助定位
DEFAULT_GAME_WINDOW_KEYWORDS = [GAME_WINDOW_TITLE_EXACT]  # 默认窗口标题搜索关键字

# 小地图截取与圆形遮罩参数
MINIMAP_RELATIVE_RECT = (0, 0, 300, 300)  # 小地图相对游戏客户区的位置，格式为 x, y, 宽, 高
MINIMAP_CIRCLE_MASK_ENABLED = True  # 是否启用圆形遮罩，只保留小地图有效圆形区域
MINIMAP_CIRCLE_AUTO_DETECT = True  # 是否自动检测小地图圆心和半径
MINIMAP_CIRCLE_LOCK_ONCE = True  # 自动检测成功后是否锁定圆形区域，避免频繁变化
MINIMAP_CIRCLE_CENTER = None  # 手动指定圆心坐标；None 表示使用小地图中心
MINIMAP_CIRCLE_RADIUS = None  # 手动指定半径；None 表示按比例计算或自动检测
MINIMAP_CIRCLE_RADIUS_RATIO = 0.36  # 未指定半径时，小地图短边乘以该比例作为半径
MINIMAP_CIRCLE_SHRINK_PX = 2  # 圆形遮罩向内收缩像素，减少边缘干扰
MINIMAP_CIRCLE_RADIUS_MIN_RATIO = 0.28  # 自动检测圆半径的最小比例
MINIMAP_CIRCLE_RADIUS_MAX_RATIO = 0.48  # 自动检测圆半径的最大比例
MINIMAP_SIFT_PREPROCESS_ENABLED = True  # SIFT 匹配前是否对小地图灰度图做 CLAHE + 锐化增强
MINIMAP_SIFT_CLAHE_CLIP_LIMIT = 2.2  # CLAHE 对比度限制，越大局部对比越强
MINIMAP_SIFT_CLAHE_TILE_GRID_SIZE = (8, 8)  # CLAHE 网格大小
MINIMAP_SIFT_SHARPEN_AMOUNT = 0.65  # 反遮罩锐化强度
MINIMAP_SIFT_SHARPEN_SIGMA = 0.8  # 反遮罩锐化的高斯模糊 sigma
PREVIEW_TARGET_FPS = 120.0  # 预览/采集线程目标帧率

# 匹配结果稳定过滤参数
MATCH_FILTER_ENABLED = True  # 是否启用匹配结果稳定过滤
MATCH_FILTER_MIN_INLIERS = 8  # 判定有效匹配所需的最少内点数量
MATCH_FILTER_MIN_GOOD_MATCHES = 10  # 判定有效匹配所需的最少优质特征点匹配数量
MATCH_FILTER_MIN_INLIER_RATIO = 0.32  # Minimum inliers / good matches for accepting a homography
MATCH_FILTER_NEAR_DIST_PX = 20  # 新匹配点距离稳定点小于该像素值时认为是同一位置
MATCH_FILTER_MAX_JUMP_PX = 90.0  # Reject a one-frame map-coordinate jump larger than this; <=0 disables
MATCH_FILTER_SWITCH_CONFIRM_FRAMES = 2  # 切换到新位置前需要连续确认的帧数
MATCH_FILTER_MEDIAN_WINDOW = 3  # 稳定点中值滤波窗口大小
MATCH_FILTER_HOLD_MISS_FRAMES = 3  # 短暂丢失匹配时继续保持旧结果的帧数
MATCH_FILTER_HOLD_LAST_ON_MISS = True  # Keep the previous coordinate instead of clearing it when matching fails
MATCH_FILTER_EMA_ALPHA = 0.36  # EMA smoothing alpha for the final map coordinate

# Minimap mask used only for SIFT matching.
MINIMAP_MATCH_MASK_ENABLED = True
MINIMAP_MATCH_MASK_INNER_SHRINK_PX = 8  # Extra inner shrink to remove border/transparent outer ring
MINIMAP_MATCH_MASK_CENTER_ICON_RADIUS_PX = 18  # Remove player/icon area around locked minimap center
MINIMAP_MATCH_MASK_REMOVE_UI_OVERLAY = True  # Remove colored icons and small bright text-like components
MINIMAP_MATCH_MASK_UI_MIN_AREA = 3
MINIMAP_MATCH_MASK_UI_MAX_AREA = 900
MINIMAP_MATCH_MASK_UI_DILATE_PX = 3

# Large-map ROI restriction. The ROI is centered on the last accepted map coordinate.
MATCH_ROI_ENABLED = True
MATCH_ROI_RADIUS_PX = 120
MATCH_ROI_MIN_KEYPOINTS = 24
MATCH_ROI_GRID_PX = 12
MATCH_ROI_CACHE_SIZE = 8

# SIFT/FLANN 主匹配参数
SIFT_USE_MSS_CAPTURE = True  # 是否优先使用 MSS 进行屏幕采集
SIFT_NFEATURES = 256  # 普通 SIFT 最大特征点数量
SIFT_CONTRAST_THRESHOLD = 0.06  # SIFT 对比度阈值，越大特征点越少但更稳定
SIFT_EDGE_THRESHOLD = 10  # SIFT 边缘阈值，控制边缘型特征过滤强度
SIFT_SIGMA = 1.2  # SIFT 高斯金字塔初始 sigma
SIFT_FLANN_TREES = 4  # FLANN KDTree 数量，越大匹配更准但更慢
SIFT_FLANN_CHECKS = 20  # FLANN 搜索检查次数，越大匹配更准但更慢
SIFT_RANSAC_REPROJ_THRESH = 4.0  # RANSAC 重投影误差阈值，用于估计单应矩阵
SIFT_TARGET_DOWNSCALE = 0.85  # 小地图参与匹配前的缩放比例
SIFT_MASK_CROP_ENABLED = True  # 是否根据遮罩裁剪匹配区域以提高速度
SIFT_QUERYPOINT_EXACT_MODE = True  # 有绿色中心点时是否启用精确查询点匹配模式
SIFT_QUERYPOINT_DISABLE_DOWNSCALE = True  # 精确查询点模式下是否禁用缩放
SIFT_QUERYPOINT_DISABLE_MASK_CROP = True  # 精确查询点模式下是否禁用遮罩裁剪
SIFT_MASK_CROP_PAD = 6  # 遮罩裁剪区域额外保留的边距像素

# 精确 SIFT 匹配、缓存与导航速度预测参数
SIFT_EXACT_NFEATURES = 0  # 精确 SIFT 最大特征点数量；0 表示不限制
SIFT_EXACT_FLANN_TREES = 5  # 精确匹配使用的 FLANN KDTree 数量
SIFT_EXACT_FLANN_CHECKS = 50  # 精确匹配使用的 FLANN 检查次数
SIFT_EXACT_RANSAC_REPROJ_THRESH = 5.0  # 精确匹配 RANSAC 重投影误差阈值
TEMPLATE_WINDOW_ENABLED = True  # 是否显示模板/导航调试窗口
TEMPLATE_WINDOW_UPDATE_EVERY_N_FRAMES = 2  # 调试窗口每隔多少帧刷新一次
PERF_LOG_INTERVAL_SEC = 1  # 性能日志输出间隔秒数
SIFT_EXACT_REFRESH_EVERY_N_FRAMES = 3  # 精确匹配强制刷新间隔帧数
SIFT_EXACT_CACHE_MAX_AGE_SEC = 0.12  # 精确匹配缓存最大可复用时间
SIFT_EXACT_CACHE_MIN_INLIERS = 10  # 精确匹配缓存可复用的最少内点数量
TRACK_PREDICT_ENABLED = True  # 是否根据移动速度预测当前位置
TRACK_PREDICT_MAX_SEC = 0.10  # 位置预测最多外推秒数
TRACK_SLOWDOWN_ENABLED = True  # 高延迟或高速时是否降低前进力度
TRACK_SLOWDOWN_LATENCY_MS = 42.0  # 触发减速的跟踪延迟阈值毫秒
TRACK_SLOWDOWN_SPEED_PX_PER_SEC = 160.0  # 触发减速的地图移动速度阈值
TRACK_SLOWDOWN_MIN_SCALE = 0.45  # 减速时前进力度的最小比例
AUTONAV_PACE_CYCLE_SEC = 0.16  # 自动前进节拍周期秒数
AUTONAV_KEEP_W_DURING_ACTIVE_MOVE = True  # 导航有效移动时是否保持 W 前进
AUTONAV_KEEP_W_FORWARD_SCALE_MIN = 0.05  # 保持 W 前进所需的最小前进力度

# 自动战斗/目标检测参数
AUTO_COMBAT_ENABLED = True  # 是否启用自动战斗线程
AUTO_COMBAT_REGION_SIZE = 320  # 目标检测截图区域尺寸，单位像素
AUTO_COMBAT_MONITOR_IDX = 1  # 使用的显示器索引
AUTO_COMBAT_MODEL_PATH = "./320.onnx"  # ONNX 目标检测模型路径
AUTO_COMBAT_INFER_MODE = "dml"  # 推理模式，例如 dml/cuda/cpu
AUTO_COMBAT_CONF = 0.5  # 目标检测置信度阈值
AUTO_COMBAT_IOU = 0.5   # NMS 去重的 IOU 阈值
AUTO_COMBAT_TARGET_CLASS_IDS = None  # 只攻击指定类别；None 表示不过滤类别
AUTO_COMBAT_MOVE_SCALE_X = 0.40  # 水平方向鼠标移动比例
AUTO_COMBAT_MOVE_SCALE_Y = 0.40  # 垂直方向鼠标移动比例
AUTO_COMBAT_MAX_MOUSE_STEP = 96  # 单次鼠标移动最大步长
AUTO_COMBAT_INFER_INTERVAL_SEC = 0.020  # 两次推理之间的最小间隔秒数
AUTO_COMBAT_FIRE_COOLDOWN_SEC = 0.005  # 连续开火的冷却时间
AUTO_COMBAT_CLICK_HOLD_SEC = 0.15  # 鼠标左键按住时长
AUTO_COMBAT_CLICK_AFTER_AIM = True  # 瞄准后是否自动点击开火
AUTO_COMBAT_USE_GAME_WINDOW_FULL = True  # 是否使用完整游戏窗口截图进行战斗检测
AUTO_COMBAT_PREVIEW_ENABLED = False  # 是否显示战斗检测预览窗口
AUTO_COMBAT_PREVIEW_WINDOW_NAME = "onnx_combat_preview"  # 战斗检测预览窗口名称
AUTO_COMBAT_PREVIEW_MAX_WIDTH = 1280  # 战斗预览窗口最大宽度
AUTO_COMBAT_PREVIEW_MAX_HEIGHT = 720  # 战斗预览窗口最大高度
AUTO_COMBAT_AIM_DEADZONE_PX = 3  # 瞄准误差小于该像素值时不移动鼠标
AUTO_COMBAT_AIM_SMOOTH_ALPHA = 0.52  # 瞄准平滑系数，越大越跟手
AUTO_COMBAT_FIRE_MAX_ERR_PX = 16.0  # 允许开火的最大瞄准误差像素
AUTO_COMBAT_LOCK_HOLD_SEC = 0.8  # 目标短暂丢失后继续锁定的时间
AUTO_COMBAT_NAV_SUPPRESS_SEC = 0.42  # 战斗时抑制自动导航鼠标控制的时间
AUTO_COMBAT_TARGET_MEMORY_SEC = 0.32  # 目标记忆保留时间
AUTO_COMBAT_LOCK_REACQUIRE_DIST_PX = 120.0  # 重新锁定目标允许的最大距离
AUTO_COMBAT_TRACK_PREDICT_SEC = 0.045  # 战斗目标位置预测时间
AUTO_COMBAT_TRACK_VEL_SMOOTH = 0.36  # 战斗目标速度平滑系数
AUTO_COMBAT_TRACK_MAX_SPEED_PX = 520.0  # 战斗目标最大可信速度像素/秒
AUTO_COMBAT_PREDICT_LOST_SEC = 0.10  # 目标丢失后仍使用预测位置的时间
AUTO_COMBAT_AIM_ACCEL_LIMIT = 10  # 瞄准输出每帧最大加速度/变化限制
AUTO_COMBAT_AIM_BRAKE_RADIUS_PX = 18.0  # 靠近目标时开始刹车减速的半径
AUTO_COMBAT_STABLE_FIRE_FRAMES = 2  # 瞄准稳定多少帧后允许开火
AUTO_COMBAT_AIM_POINT_Y_RATIO = 0.40  # 目标框内瞄准点的垂直比例，越小越靠上
AUTO_COMBAT_CENTER_DEADZONE_PX = 4  # 屏幕中心附近的额外死区像素
AUTO_COMBAT_CLOSE_RADIUS_PX = 20.0  # 近距离误差半径，用于降低修正力度
AUTO_COMBAT_FORCE_STEP_ERR_PX = 6.0  # 误差超过该值时强制至少移动一步
AUTO_COMBAT_CLOSE_GAIN_SCALE = 0.62  # 近距离瞄准增益缩放
AUTO_COMBAT_ZERO_CROSS_DAMP = 0.28  # 误差过零时的阻尼系数，减少来回抖动
AUTO_COMBAT_DERIVATIVE_ALPHA = 0.40  # 误差变化率平滑系数
AUTO_COMBAT_OUTPUT_ALPHA = 0.52  # 鼠标输出平滑系数
AUTO_COMBAT_OUTPUT_SLEW = 5.0  # 鼠标输出斜率限制，控制突变
AUTO_COMBAT_AXIS_LOCK_RATIO = 2.1  # 主轴锁定比例，避免次轴小抖动
AUTO_COMBAT_AXIS_LOCK_SCALE = 0.42  # 次轴被锁定时的缩放比例
AUTO_COMBAT_INTERFRAME_CONTINUE_SEC = 0.018  # 帧间短时间延续上次瞄准输出
AUTO_COMBAT_NUM1_TAP_ENABLED = True  # 是否自动按数字键 1
AUTO_COMBAT_NUM1_TAP_INTERVAL_SEC = 2.0  # 自动按数字键 1 的最小间隔秒数
AUTO_COMBAT_NUM1_TAP_HOLD_SEC = 0.05  # 数字键 1 按住时长
AUTO_COMBAT_NUM1_TAP_VK = 0x31  # 数字键 1 的虚拟键码

# 血量数字 OCR 与自动按 X 参数
BLOOD_OCR_ENABLED = True  # 是否启用血量数字识别
BLOOD_TEMPLATE_PATH = _resolve_existing_path("./PNG/blood.png", "./png/blood.png")  # 血量模板图片路径
BLOOD_TRIGGER_CURRENT_LT = 60  # 当前血量低于该值时触发按住 X
BLOOD_PARSE_INTERVAL_SEC = 0.12  # 血量 OCR 解析间隔秒数
BLOOD_RELOCATE_INTERVAL_SEC = 1.0  # 血量区域重新定位间隔秒数
BLOOD_ANCHOR_RIGHT_RATIO = 0.45  # 血量模板右侧锚点占比
BLOOD_ANCHOR_MATCH_THRESHOLD = 0.35  # 血量锚点匹配阈值
BLOOD_CHAR_SCORE_THRESHOLD = 0.24  # 单个数字字符识别最低得分
BLOOD_CHAR_SIZE = (24, 36)  # 数字字符归一化尺寸，格式为 宽, 高
BLOOD_DIGIT_MIN_HEIGHT_RATIO = 0.38  # 数字连通区域最小高度比例
BLOOD_X_KEY_VK = 0x58  # X 键虚拟键码

# 小地图绿色标记与箭头方向识别参数
GREEN_MARKER_LOWER_HSV = (35, 80, 80)  # 绿色人物/位置标记 HSV 下限
GREEN_MARKER_UPPER_HSV = (95, 255, 255)  # 绿色人物/位置标记 HSV 上限
GREEN_MARKER_MIN_AREA = 8  # 绿色标记有效轮廓最小面积
GREEN_MARKER_MAX_AREA = 2200  # 绿色标记有效轮廓最大面积
GREEN_CENTER_LOCK_ENABLED = True  # 是否首次识别绿色中心后锁定中心点
ARROW_CENTER_ROI_SIZE = 70  # 方向箭头检测中心区域尺寸
ARROW_HSV_LOWER = (35, 60, 45)  # 方向箭头 HSV 下限
ARROW_HSV_UPPER = (95, 255, 255)  # 方向箭头 HSV 上限
ARROW_AREA_MIN = 15  # 方向箭头有效轮廓最小面积
ARROW_AREA_MAX = 2200  # 方向箭头有效轮廓最大面积
ARROW_SMOOTH_WINDOW = 7  # 箭头角度平滑窗口大小

# 方向模板兜底识别参数
DIRTPL_ENABLED = True  # 是否启用方向模板识别
DIRTPL_CENTER_ROI_SIZE = 70  # 方向模板识别中心区域尺寸
DIRTPL_BIN_THRESHOLD = 127  # 方向模板二值化阈值
DIRTPL_DETECT_EVERY_N_FRAMES = 1  # 每隔多少帧执行一次方向模板识别
DIRTPL_MAX_DISTANCE = 20  # 模板汉明距离最大允许值
DIRTPL_MAX_NORM_DISTANCE = 0.38  # 模板归一化距离最大允许值
DIRTPL_ACCEPT_DELTA_DEG = 85.0  # 新方向与上次方向最大允许角度差
DIRTPL_SMOOTH_WINDOW = 3  # 方向模板角度平滑窗口大小
DIRTPL_PRIMARY_STRONG_DISTANCE = 16  # 强模板匹配的最大汉明距离
DIRTPL_PRIMARY_STRONG_NORM_DISTANCE = 0.24  # 强模板匹配的最大归一化距离
DIRTPL_PRIMARY_BLEND_WEIGHT = 0.78  # 模板方向与箭头方向融合时模板的权重
DIRTPL_PRIMARY_OVERRIDE_MAX_DELTA_DEG = 110.0  # 模板覆盖箭头方向时允许的最大角度差
DIRTPL_PRIMARY_PREFER_TEMPLATE = True  # 模板匹配足够强时是否优先使用模板方向
DIRTPL_TXT_CANDIDATES = (  # 方向模板文本文件候选路径
    './三角洲方向.txt'
)
DIRTPL_ALLOWED_DIRECTIONS = {'东', '南', '西', '北', '东北', '东南', '西北', '西南'}  # 允许识别的中文方向集合
DIRTPL_DIRECTION_TO_BEARING = {  # 中文方向到游戏方位角的映射，北为 0 度顺时针增加
    '北': 0.0,
    '东北': 45.0,
    '东': 90.0,
    '东南': 135.0,
    '南': 180.0,
    '西南': 225.0,
    '西': 270.0,
    '西北': 315.0,
}

# A* 路线地图与路径规划参数
VISUAL_ASTAR_ROUTE_SOURCE = "./PNG/SIFT_main_Route.png"  # A* 路线源图路径
VISUAL_ASTAR_ROUTE_BINARY = "./PNG/SIFT_main_Route_Test.png"  # A* 二值化路线图输出/使用路径
VISUAL_ASTAR_BIN_THRESHOLD = 210  # 路线图二值化阈值
ASTAR_MAP_IMAGE = VISUAL_ASTAR_ROUTE_BINARY  # A* 寻路使用的地图图片路径
ASTAR_GRID_CELL_SIZE = 4  # A* 网格单元大小，单位像素
ASTAR_WHITE_IS_WALKABLE = True  # 二值图中白色是否表示可行走区域
ASTAR_WALKABLE_MIN_RATIO = 0.06  # 网格中可行走像素占比达到该值才视为可走
ASTAR_WALKABLE_OPEN_KERNEL = 0  # 可走区域形态学开运算核大小；0 表示不处理
ASTAR_OBSTACLE_INFLATE_PX = 0  # 障碍物膨胀像素，增加可避让边界
ASTAR_REPLAN_INTERVAL = 0.35  # A* 重新规划路径的最小间隔秒数
ASTAR_LOOKAHEAD_STEPS = 8  # 导航沿路径向前看的节点步数
ASTAR_GOAL_REACH_PX = 6.0  # 判定到达目标的距离阈值像素
ASTAR_FINAL_APPROACH_PX = 34.0  # 进入终点近距离处理的距离阈值
ASTAR_GOAL_REACH_CONFIRM_FRAMES = 4  # 到达终点需要连续确认的帧数
ASTAR_GOAL_REACH_TAIL_NODES = 2  # 接近路径末尾多少个节点时允许终点判定
ASTAR_OVERLAY_ALPHA = 0.48  # 调试叠加路径图的透明度
ASTAR_AUTO_GOAL_ENABLE = True  # 是否自动选择 A* 目标点
SPAWN_ROUTE_AUTO_ENABLE = True  # 是否根据出生点自动选择路线目标
SPAWN_TEMPLATE_DIR = _resolve_existing_path("./spawn_templates") or "./spawn_templates"  # 出生点模板目录
SPAWN_LEFT_POINT_PATH = _resolve_existing_path(
    "./point_png/left_point.png",
    "./png/left_point.png",
    "./PNG/left_point.png",
)  # 左侧目标点模板路径
SPAWN_RIGHT_POINT_PATH = _resolve_existing_path(
    "./point_png/right_point.png",
    "./point_png/lright_point.png",
    "./png/right_point.png",
    "./PNG/right_point.png",
    "./png/lright_point.png",
    "./PNG/lright_point.png",
)  # 右侧目标点模板路径
SPAWN_TEMPLATE_MIN_SCORE = 0.40  # 出生点模板匹配最低得分
SPAWN_MATCH_MAX_DIST_PX = 220.0  # 当前点到出生点模板中心的最大匹配距离
SPAWN_POINT_SIFT_RATIO = 0.90  # 出生点目标图 SIFT 比率测试阈值
SPAWN_POINT_MIN_MATCH_COUNT = 4  # 出生点目标图 SIFT 最少优质匹配数量
SPAWN_POINT_MIN_INLIERS = 4  # 出生点目标图 SIFT 最少内点数量
ASTAR_PROGRESS_SEARCH_AHEAD = 56  # 路径进度匹配时向前搜索的节点数量
ASTAR_PROGRESS_SEARCH_BACK = 8  # 路径进度匹配时向后搜索的节点数量
ASTAR_PROGRESS_MAX_JUMP = 14  # 路径进度单次允许跳跃的最大节点数
ASTAR_PATH_SMOOTH_ITER = 2  # 路径平滑迭代次数
ASTAR_PATH_RESAMPLE_STEP_PX = 6.0  # 路径重采样步长像素

# 自动导航主开关、朝向与卡住恢复参数
AUTONAV_ENABLED = True  # 是否默认启用自动导航
AUTONAV_PAUSE_ON_HOLD_STATE = True  # 按住暂停键/保持状态时是否暂停导航
HEADING_MISS_MAX_FRAMES = 4  # 连续丢失朝向多少帧后认为朝向不可用
HEADING_MAX_STALE_SEC = 0.18  # 朝向数据最大允许陈旧时间
AUTONAV_STUCK_DETECT_ENABLED = True  # 是否启用卡住检测
AUTONAV_STUCK_WINDOW_SEC = 1.15  # 卡住检测统计窗口秒数
AUTONAV_STUCK_MIN_MOVE_PX = 9.0  # 统计窗口内移动小于该像素值视为可能卡住
AUTONAV_STUCK_MIN_GOAL_DIST_PX = 26.0  # 距离目标小于该值时不触发卡住恢复
AUTONAV_STUCK_COOLDOWN_SEC = 1.35  # 两次卡住恢复之间的冷却时间
AUTONAV_RECOVERY_BACK_SEC = 0.32  # 卡住恢复时后退持续时间
AUTONAV_RECOVERY_TURN_SEC = 0.42  # 卡住恢复时转向持续时间
AUTONAV_RECOVERY_TURN_MOUSE_DX = 22  # 卡住恢复时每次转向鼠标水平移动量
AUTONAV_RECOVERY_BACKOFF_ON_OBSTACLE_ONLY = True  # 是否仅在障碍场景中启用后退恢复
AUTONAV_RECOVERY_JUMP_ON_OBSTACLE_ONLY = True  # 是否仅在障碍场景中启用跳跃恢复
AUTONAV_RECOVERY_JUMP_HOLD_SEC = 0.08  # 跳跃恢复时空格按住时长
AUTONAV_OBSTACLE_JUMP_MAX_HEADING_ERR_DEG = 16.0  # 允许跳跃越障的最大朝向误差角度
AUTONAV_OBSTACLE_JUMP_MAX_CTE_PX = 8.0  # 允许跳跃越障的最大路径横向误差
AUTONAV_OBSTACLE_JUMP_MAX_STUCK_DISP_PX = 3.6  # 触发跳跃越障时允许的最大卡住位移

# ORCA 避障与路线恢复参数
AUTONAV_ORCA_ENABLED = True  # 是否启用 ORCA 局部避障
AUTONAV_ORCA_NEIGHBOR_DIST = 72.0  # ORCA 观察邻近障碍/代理的距离
AUTONAV_ORCA_TIME_HORIZON = 1.0  # ORCA 避障时间视野秒数
AUTONAV_ORCA_AGENT_RADIUS = 6.0  # ORCA 中自身代理半径像素
AUTONAV_ORCA_MAX_SPEED = 52.0  # ORCA 期望最大速度像素/秒
AUTONAV_ORCA_BLOCK_AHEAD_PX = 20.0  # ORCA 前方虚拟阻挡点距离
AUTONAV_TRACK_LOSS_W_HOLD_SEC = 0.28  # 跟踪短暂丢失时继续按 W 的时间
AUTONAV_OBSTACLE_SIDESTEP_ENABLED = True  # 是否启用障碍物侧移恢复
AUTONAV_OBSTACLE_SIDESTEP_SEC = 0.30  # 侧移恢复持续时间
AUTONAV_OBSTACLE_SIDESTEP_FORWARD_PROGRESS_MIN_PX = 4.5  # 侧移时判定有前进进展的最小像素
AUTONAV_OBSTACLE_SIDESTEP_PROGRESS_MAX_MOVE_PX = 18.0  # 触发侧移恢复时允许的最大移动量
AUTONAV_OBSTACLE_SIDESTEP_MAX_HEADING_ERR_DEG = 24.0  # 允许侧移恢复的最大朝向误差角度
AUTONAV_OBSTACLE_KEEP_W_HOLD_SEC = 0.28  # 障碍恢复后继续保持 W 的时间
AUTONAV_OBSTACLE_SIDESTEP_COOLDOWN_BONUS_SEC = 0.24  # 侧移恢复额外冷却时间
AUTONAV_NEAR_ROUTE_TURN_LIMIT_ENABLED = True  # 靠近路线时是否限制转向幅度
AUTONAV_NEAR_ROUTE_TURN_LIMIT_CTE_PX = 20.0  # 触发近路线转向限制的横向误差阈值
AUTONAV_NEAR_ROUTE_TURN_LIMIT_MOUSE_DX = 14  # 近路线转向限制下的最大鼠标水平移动量

# 低速自动双击空格参数
AUTONAV_LOW_SPEED_DOUBLE_SPACE_ENABLED = True  # 低速/原地时是否自动双击空格
AUTONAV_LOW_SPEED_DOUBLE_SPACE_THRESHOLD_PX_S = 2.0  # 触发双击空格的速度阈值像素/秒
AUTONAV_LOW_SPEED_DOUBLE_SPACE_COOLDOWN_SEC = 1.25  # 双击空格触发冷却时间
AUTONAV_LOW_SPEED_DOUBLE_SPACE_HOLD_SEC = 0.018  # 每次空格按住时长
AUTONAV_LOW_SPEED_DOUBLE_SPACE_INTERVAL_SEC = 0.035  # 两次空格之间的间隔时长
