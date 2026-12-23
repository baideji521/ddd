// 从旧版 ai-task.js SITES.gemini 提取的实测配方（选择器 + 发送键识别）。
export default {
  label: "Gemini",
  url: "https://gemini.google.com/app",
  editors: ["div.ql-editor[contenteditable='true']", "rich-textarea div[contenteditable='true']", "[contenteditable='true']", "textarea"],
  answers: ["message-content.model-response-text", ".model-response-text", "model-response", ".markdown"],
  sends: ["div.send-button-container button", "gem-icon-button.send-button button", "button[aria-label*='发送']", "button[aria-label*='Send']", "button.mat-mdc-icon-button[aria-label*='发送']", "button[mattooltip*='发送']"],
  sendSkip: "停止|stop|取消|录音|麦克风|mic|语音|图片生成|制作|canvas|research|学习|上传|attach|添加|新对话|new chat",
  cards: ["[data-test-id='file-name']", "uploader-file-preview", "[data-test-id='file-preview']", ".file-preview", "xap-uploader-file-preview"],
  newChat: "发起新对话|新对话|新聊天|new chat|new-chat",
  // 实测：Gemini 上带 files 的 ClipboardEvent 派给 .ql-editor 一次就挂上
  attachMode: "paste",
  stopMarks: /已停止|停止生成|停止回答|已中断|stopped generating|generation stopped/gi,
};
