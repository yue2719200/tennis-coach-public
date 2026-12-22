export const $ = (selector, root = document) => root.querySelector(selector);
export const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

export const state = {
  view: "dashboard",
  settings: null,
  sessions: [],
  sessionsRequest: 0,
  draft: null,
  roi: null,
  roiDraft: null,
  uploadXhr: null,
  uploadCancelled: false,
  jobId: null,
  jobTimer: null,
  jobHand: "right",
  jobErrors: 0,
  liveSeq: -1,
  liveProbeInFlight: false,
  currentSessionId: null,
  detailRequest: 0,
  detailAbort: null,
  detail: null,
  tracking: null,
  overlayRaf: null,
  overlayVideoCb: null,
  overlayLastKey: "",
  insights: null,
  insightShotKind: "return",
  insightRequest: 0,
  insightTrendTone: "all",
  insightTrendPoints: [],
  detailBack: "history",
  cloudTimer: null,
  batch: null,
  batchRoiDraft: null,
  deleteTarget: null,
  gptPrompt: "",
  gptPackBusy: new Set(),
};

export const BONES = [
  [11, 12], [11, 13], [13, 15], [12, 14], [14, 16],
  [11, 23], [12, 24], [23, 24], [23, 25], [25, 27],
  [24, 26], [26, 28], [27, 31], [28, 32], [27, 29], [28, 30],
];

export const STAGE_LABELS = {
  starting: "正在准备分析环境",
  scan: "正在逐帧扫描人体姿态",
  detect: "正在识别挥拍候选",
  detail: "正在精细分析关键挥拍",
  metrics: "正在计算动作指标",
  report: "正在生成建议与复盘",
  done: "分析完成",
};

export const STEP_BY_STAGE = { starting: 0, scan: 0, detect: 1, detail: 2, metrics: 2, report: 3, done: 3 };

export const STATUS_LABELS = { good: "表现较稳", watch: "建议关注", info: "节奏提示", unknown: "数据不足" };
export const SEVERITY_LABELS = { high: "优先", medium: "关注", low: "提示" };
export const TREND_TONE_OPTIONS = [
  ["all", "全部"], ["forehand", "正手"], ["backhand", "反手"], ["serve", "发球"], ["random", "随机混合"], ["other", "其他"],
];
export const CLOUD_STATUS_LABELS = {
  not_sent: "未发送", queued: "排队等待", working: "云端处理中", done: "结果待导入", failed: "云端失败", imported: "已导入",
};
export const CLOUD_STAGE_LABELS = {
  queued: "等待 Worker 领取", claimed: "Worker 已领取", pose: "姿态重算", report: "生成复盘报告",
  footwork: "跑动与步法估算", ai_coach: "AI 教练复盘", packaging: "打包结果", syncing: "等待云盘同步压缩包",
  done: "处理完成", failed: "处理失败",
};
export const SCENE_LABELS = { ball_machine: "发球机", court: "网球场", unspecified: "未分类" };
export const STROKE_LABELS = { auto: "自动识别", forehand: "正手", backhand: "反手", serve: "发球", random: "随机混合" };
export const BATCH_SCENE_OPTIONS = [["", "请选择场景"], ["ball_machine", "发球机"], ["court", "网球场"]];
export const BATCH_STROKE_OPTIONS = [["auto", "自动识别"], ["forehand", "正手"], ["backhand", "反手"], ["serve", "发球"], ["random", "随机混合"]];
export const MAX_BATCH_FILES = 12;
