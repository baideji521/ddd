// 从旧版 ai-task.js SITES.deepseek 提取的实测配方（2026-09 改版后）。
export default {
  label: "DeepSeek",
  url: "https://chat.deepseek.com/",
  editors: ["textarea[placeholder]", "textarea", "[contenteditable='true']"],
  answers: [".ds-markdown", "[class*='ds-markdown']", "[class*='_md_']", "[class*='markdown']"],
  sends: [".ds-button--primary.ds-button--filled[role='button']"],
  sendsAreExact: true,
  sendSkip: "深度思考|联网搜索|智能搜索|deepthink|搜索|search|上传|attach|添加|新对话|new chat|停止|stop|语音|录音|mic|r1",
  disabledClass: "ds-button--disabled",
  // 停止键与发送键共用 class，只有 svg path 以 "M2 4.88" 开头能区分
  stopSvgPrefix: "M2 4.88",
  cards: ["._6d1b417 .ds-animated-size-item", ".ds-animated-size-item"],
  newChat: "开启新对话|新对话|新聊天|new chat",
  attachMode: "drop",
  stopMarks: /已停止|停止生成|停止回答|已中断|stopped generating|generation stopped/gi,
};
