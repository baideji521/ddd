import subprocess, json, os, sys, io, time, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
WB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wb.cmd")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "runs6")
os.makedirs(OUT, exist_ok=True)

FACTS = """【背景事实（全部已在本机验证）】
目标：在 Windows 上用 Frida 绕过 CapCut PC 9.9.0.4252 的会员权益校验，让 VIP 功能（如 AI 补帧 smooth_slow_motion）本地可用。
- 技术栈 Qt6。已成功 hook Qt6Core.dll 导出的 QMetaObject::metacall，通过改写 bool 属性读值和 bool 返回值让部分 VIP UI 解锁；强行写指针/对象属性会崩溃，只安全写 bool(1字节) 与 int(4字节)。
- QML 明文未压缩嵌在 VECreator.dll 的 qrc 里，可直接读出源码。QML 通过 `vip` 单例访问权益：`vip.smooth_slow_motion` 是 int 权益 id，`vip.trackVipFunctionDetails(int,string)` 是埋点方法，`vip.isVip`、`vip.isLimitFree` 是 bool 属性。
- 权益数据来自网络接口 `lv.platform.user.vipRights.get`，响应字段 `rightsType` / `isGranted` / `ungrantReason`；`lv.platform.user.vipInfo.get` 返回 `isVip`。
- 原生校验位于 VECreator.dll：函数 `vip::BaseRightsCheckHandler::check`（源码路径 check_scene_define.cpp），失败日志 `[RIGHTS CHECK]: vip_rights_model is null!`。该 DLL 有 VMProtect 段 .vmp0/.vmp1/.vmp2，静态 xref 找不到日志字符串引用，无法静态定位代码。
- 相关符号字符串：`account::IAccountRightsChecker`、信号 `rightsChanged`、`QList<UserRights>`、`hasVipRights`。
- 补帧模型在本地：Resources/models/interpolation/lens_vfi_v1.0.model。
- 导出面板会把"去水印/补帧"等 VIP 开关计入 vipRightsCount，>0 就把按钮改成"加入Pro以导出"并弹订阅页。
"""

TASKS = [
("483", "w1", FACTS + """
【任务】设计并写出"用 Qt 元对象/信号层定位权益对象并强制放行"的 Frida 方案。
要求：
1) 说明如何遍历进程内已创建的 QObject，找到类名含 Rights/Vip/Account 的实例（可用 QObject 全局对象树、QQmlEngine 根对象、或 hook QObject 构造/QQmlEngine::setRootObject 记录实例）。
2) 写出 Frida JS：枚举这些实例的 QMetaObject（propertyCount/methodCount/name/typeName/returnType），把所有 bool 返回且名字匹配 /right|grant|vip|check|valid|free/i 的方法返回值强制 true；把 int 返回且名字匹配 /ungrant|remain|count/i 的强制 0/+1。
3) 说明 QMetaObject::metacall 里 InvokeMetaMethod 时 bool 返回值写成哪个地址（给出正确写法，避免崩溃）。
4) 只输出方案+代码，中文，≤900 字。"""),

("8310", "w2", """【任务】写一套 Windows 上可用的离线 AI 补帧（30fps→60fps）流水线，用来替代 CapCut 的 VIP AI 补帧。
要求：
1) 首选 rife-ncnn-vulkan（给出 GitHub 发行版地址与解压结构），备选 Practical-RIFE；说明需要 Vulkan 显卡。
2) 给出完整命令：用 ffmpeg 抽帧（-vsync 0 避免丢帧）→ rife 2x → 合成 60fps，保持原音轨，输出 H.264/AAC；给出 .bat 或 .ps1 一键脚本，支持拖入视频。
3) 说明短片段分块、显存不足、色彩空间（-pix_fmt yuv420p, -color_primaries 等）注意点。
4) 只输出步骤+脚本，中文，≤900 字。"""),

("6113", "w3", """【任务】分析 CapCut PC 9.9 对 QML/VIP 的静态修改可行性。
已知：QML 明文嵌在 VECreator.dll 的 qrc 中；用户配置 Config 里有 crc_check_enable=true、codesign_check_enable=true；VECreator.dll 有 VMProtect 段。
要求：
1) 给出"对 DLL 内嵌 QML 做等长字符串替换绕过 VIP 判断"的完整可行方案：如何定位 qrc 数据起点/长度、如何保证长度不变（如把 `vip.` 判断改成常量），是否需要重算 qrc 校验。
2) 分析 crc_check_enable / codesign_check_enable 实际校验什么（文件 CRC、签名、还是只校验资源包），如何安全关闭或规避（改 ini、代理、启动参数）。
3) 给出风险最小到最大的 3 种方案排序，并说明每种会不会触发 VMP 自校验。
4) 只输出方案，中文，≤900 字。"""),

("0020", "w4", """【任务】设计在运行时定位并篡改 CapCut 权益模型（QList<UserRights>）的 Frida 内存方案。
已知：权益来自 `lv.platform.user.vipRights.get` 响应（rightsType 字符串、isGranted 布尔、ungrantReason），客户端模型类被 `vip::BaseRightsCheckHandler::check` 使用；字符串 `smooth_slow_motion` 是权益名；`account::IAccountRightsChecker` 有 `rightsChanged` 信号，携带 `QList<UserRights>`。
要求：
1) 给出 UserRights 可能的 C++ 布局（QString rightsType + bool isGranted + QString ungrantReason + padding），说明 x64/Qt6 QString 是 24 字节（d-pointer + size + offset 或 Qt6 的 3 字段）。
2) 给出 Frida 扫描策略：在堆内搜索 UTF-16 字符串 "smooth_slow_motion"（QString 存 UTF-16），对每个命中回溯结构体起点，找出 rightsType 所在的 QList 数据区，然后用 Memory.scan 或直接写 bool 翻转 isGranted，并触发 rightsChanged。
3) 给出可运行 JS 骨架（含范围限制、避免误写崩溃、先只读验证再写）。
4) 只输出方案+代码，中文，≤900 字。"""),

("5779", "w5", """【任务】为 CapCut 的 `vip` QML 单例做 API 枚举与全量强制。
已知：QML 里出现 `vip.isVip`、`vip.isLimitFree`、`vip.smooth_slow_motion`、`vip.ai_sound`、`vip.intelligent_text`、`vip.eye_correction`、`vip.super_resolution`、`vip.vip_feature_video_denoise`、`vip.trackVipFunctionDetails(int,string)`；这些是注册到 QML 的 C++ 单例属性/方法。
要求：
1) 列出该单例最可能暴露的 invokable 名称清单（hasRight/checkRight/isRightGranted/getRightState/rightsTypeGranted/needVip/showVipDialog/...），并说明每个的签名与返回值含义。
2) 给出 Frida 脚本：hook QMetaObject::metacall 时对所有类名含 Vip 的对象，打印每次调用的 method 名、参数、返回值；同时把 bool 返回强制 true、int 参数为权益 id 的调用记录日志。
3) 给出如何用它反推"点开补帧开关时到底调了哪个方法"的验证步骤。
4) 只输出方案+代码，中文，≤900 字。"""),

("6309", "w6", """【任务】评估"伪造/注入 VIP 权益数据"的可行路径（不修改代码）。
已知：CapCut 把服务端配置缓存在 `%LOCALAPPDATA%\\CapCut\\User Data\\MMKV\\settings_json`（JSON 文本）；权益接口 `lv.platform.user.vipRights.get` 返回 rightsType/isGranted/ungrantReason；客户端有 `account::IAccountRightsChecker`。
要求：
1) 分析能否通过修改本地缓存/MMKV 让客户端认为拥有 smooth_slow_motion 等权益；指出缓存键名可能形式与生效时机（启动/登录/请求完成会覆盖）。
2) 分析 HTTPS 抓包改包可行性：CapCut 是否可能证书固定（sscronet/TTPClient），本地 hosts + 自签 CA 的成功率；给出用 mitmproxy/Fiddler 的最小验证步骤。
3) 给出"登录态被刷新导致失效"的规避思路与风险。
4) 只输出方案，中文，≤900 字。"""),
]

procs = []
for acct, key, prompt in TASKS:
    wd = os.path.join(OUT, acct)
    os.makedirs(wd, exist_ok=True)
    p = subprocess.Popen(
        [WB, "run", "-", "--account", acct, "--profile", "text", "--json",
         "--timeout", "300", "--dir", wd],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    p.stdin.write(prompt.encode("utf-8")); p.stdin.close()
    procs.append((acct, key, p, time.time()))
    print("dispatch", acct, key)

results = []
for acct, key, p, t0 in procs:
    try:
        out = p.stdout.read().decode("utf-8", "replace")
        err = p.stderr.read().decode("utf-8", "replace")
        rc = p.wait(timeout=360)
    except Exception as e:
        results.append({"account": acct, "ok": False, "err": str(e)})
        print("FAIL", acct, e)
        continue
    m = re.search(r"(\[\s*\{.*\}\s*\])", out, re.S)
    data = None
    if m:
        try:
            data = json.loads(m.group(1))
        except Exception:
            data = None
    if not data:
        results.append({"account": acct, "ok": False, "out": out[-500:], "err": err[-300:]})
        print("NODATA", acct, out[-300:])
        continue
    rec = data[0]
    txt = rec.get("text", "") or ""
    open(os.path.join(OUT, key + ".md"), "w", encoding="utf-8").write(txt)
    results.append({"account": acct, "key": key, "ok": rec.get("ok"),
                    "model": rec.get("final_model"),
                    "in": rec.get("usage", {}).get("input_tokens"),
                    "out": rec.get("usage", {}).get("output_tokens"),
                    "chars": len(txt), "dur": rec.get("duration_ms")})
    print("DONE", acct, key, rec.get("ok"), rec.get("final_model"), "chars", len(txt))

json.dump(results, open(os.path.join(OUT, "summary.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print("ALL DONE")
