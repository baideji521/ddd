# AutoDL.Art 镜像市场检索经验（2号，2026-12-22建）

## 站点：autodl.art/app/market
- URL 格式：https://www.autodl.art/app/market?search=<关键词>
- 必须 browser_goto + browser_snapshot(text=true)，**不要用 hub_cmd kind=web tool=fetch**：SSR 只吐骨架屏，正文数字全在 JS 里，fetch 拿不到。
- snapshot 的 nodes 里只有 link/button 名，卡片上的"点赞数 / 更新时间 / 运行次数"是纯文本节点，limit 4000 会被后面的 radio/button 挤掉 → **要拿赞和更新时间得加大 limit 或进详情页**。
- goto 回执自带 broughtFront/foreground/tabId，可直接当置前证据。

## 已验证搜索结果（只看不开机，未点任何"创建并开机"）
### search=角色替换 → 全部(6)
1. MiniMax-H3角色替换
2. 电商模特多视角角色IP批量姿势修改神器
3. 洛书智创
4. 电商视频复刻MinimaxH3
5. 漫剧音画同步工作流-完美适配字字动画
6. LianG-AI短剧工作台

### search=SteadyDancer → 全部(88)（首条精确命中，其余是模糊匹配灌水）
1. **SteadyDancer-各种骨骼绑定-更好的动作迁移** ← 本单目标
2. sd2.0视频sd2.5即梦火山引擎视频大模型api生成视频we
3. Step3-VL-10B-WEBUI
（后面还有 FaceFusion图片视频换脸 / Facefusion-AI换脸 / zealman-musubi-GUI 等换脸类可作备选）

## 下一步有效路径（当前有效，不是坑）
要拿点赞+更新时间：browser_click 进 SteadyDancer 那条 link 的详情页再 snapshot 一次，详情页有作者/更新时间/使用量。