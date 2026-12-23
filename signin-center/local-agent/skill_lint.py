# skill_lint: 技能规范自检(00模板配套)。硬失败>0退出1;警告只报数不拦旧技能。
# 用法: python D:\签到中心\local-agent\skill_lint.py
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
SKILLS = r'D:\模型\技能库'
GENERIC = {'打开', '问', '修', '停', '文件', '状态', '通用', '验收', '链接', '进度'}
fails, warns = [], []
idx_path = os.path.join(SKILLS, '技能列表.md')
t = open(idx_path, encoding='utf-8').read()
rows = re.findall(r'^\|\s*([0-9]+[a-z]?)\s+([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|\s*([^|]+?\.md)\s*\|', t, re.M)
seen_file, seen_num = {}, {}
for num, nm, cat, desc, kw, fn in rows:
    fn, nm = fn.strip(), nm.strip()
    if fn in seen_file: fails.append(f'索引重复文件 {fn}')
    seen_file[fn] = num
    if num in seen_num: warns.append(f'撞号 {num}: {seen_num[num]} / {nm}({fn})')
    seen_num.setdefault(num, nm)
    if not os.path.exists(os.path.join(SKILLS, fn)): fails.append(f'索引文件不存在 {fn}')
    kws = [k.strip() for k in re.split(r'[/,，]', kw) if k.strip()]
    if not (2 <= len(kws) <= 12): warns.append(f'{fn} 触发词{len(kws)}个(宜3-8)')
    if kws and all(k in GENERIC for k in kws): fails.append(f'{fn} 触发词全是通用词,必误命中')
    if len(desc.strip()) > 90: warns.append(f'{fn} description{len(desc.strip())}字>90,吃token')
# 正文规范:大小/行数硬上限,章节缺失只警告(旧技能逐步补,新技能照00模板)
REQ = [('一句话',('一句话',)), ('顺序',('顺序','步骤','流程')), ('坑',('坑','禁','硬规矩')), ('验收',('验收','回执'))]
for fn in seen_file:
    p = os.path.join(SKILLS, fn)
    if not os.path.exists(p): continue
    b = open(p, 'rb').read(); s = b.decode('utf-8', 'replace'); lines = s.count('\n') + 1
    if len(b) > 8000: warns.append(f'{fn} {len(b)}字节>8000,拆附件瘦身')
    if lines > 100: warns.append(f'{fn} {lines}行>100,拆阶段文件')
    miss = [r for r, syn in REQ if not any(x in s for x in syn)]
    if miss: warns.append(f'{fn} 缺章节{"/".join(miss)}(新技能不许缺)')
# 00模板本身必须齐全
tpl = os.path.join(SKILLS, '00-技能规范模板.md')
if not os.path.exists(tpl):
    fails.append('缺00-技能规范模板.md')
else:
    s = open(tpl, encoding='utf-8').read()
    for sec in ['索引行模板', '正文模板', '没技能自建', 'bug写回', 'skill_lint']:
        if sec not in s: fails.append(f'00模板缺章节 {sec}')
# 命中用例: (任务, 必须命中, 不许命中) 新增技能往这里加一行
CASES = [
    ('不用浏览器,修server.py报错E1003', ['03-修代码找根.md'], ['01-浏览器操作-AI好帮手.md', '08-问Gemini.md']),
    ('问Gemini旧会话读回复', ['08-问Gemini.md', '01-浏览器操作-AI好帮手.md'], ['09-问ChatGPT.md', '10-问Grok.md']),
    ('新建技能模板防乱写,没技能自建', ['00-技能规范模板.md'], []),
    ('完善技能瘦身删旧,bug写回技能', ['00-技能规范模板.md'], []),
    ('UI界面美化去AI味', ['27-UI设计-去AI味.md'], ['30-去AI味文案.md']),
    ('收件箱8488打开成品链接', ['12-收件箱8488.md'], ['17-中转收件箱8488.md']),
    ('派单8488 api/run删号重排', ['17-中转8488派单接口.md'], ['32-角色表与简报账本.md']),
    ('问Gemini上下文满开新话题补齐背景', ['08-问Gemini.md'], []),
    ('TRAE挂件正在更新卡死刷新死循环', ['14-签到-TRAECN.md'], []),
    ('TRAE多账号machine_id共用同设备9095', ['14-签到-TRAECN.md'], []),
    ('同站同问题派单去重别重复派两号', ['08-问Gemini.md'], []),
    ('剪映导入素材导出视频', ['05-剪辑.md'], []),
    ('随便写个文件hello', [], ['01-浏览器操作-AI好帮手.md', '03-修代码找根.md']),
]
try:
    import server as srv
    for task, must, mustnot in CASES:
        got = srv.pick_skills(task)
        for m in must:
            if m not in got: fails.append(f'命中失败 [{task}] 应含{m} 实得{got}')
        for m in mustnot:
            if m in got: fails.append(f'误命中 [{task}] 不应含{m} 实得{got}')
    hit_ok = len(CASES)
except Exception as e:
    fails.append(f'pick_skills导入失败 {e}'); hit_ok = 0
print(f'索引{len(rows)}行 命中用例{hit_ok}条 硬失败{len(fails)} 警告{len(warns)}')
for f in fails: print('FAIL', f)
for w in warns: print('WARN', w)
print('PASS' if not fails else 'NOT-PASS', f'fails={len(fails)} warns={len(warns)}')
sys.exit(1 if fails else 0)
