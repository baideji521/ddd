# -*- coding: utf-8 -*-
import subprocess, sys, time, os
HERE=r'D:\签到中心\mcp-relay'
skill=open(os.path.join(HERE,'gemini_skill_full.md'),encoding='utf-8').read()
kb=open(os.path.join(HERE,'gemini_kb_full.md'),encoding='utf-8').read()
full='【合成技能 SKILL.md 全文】\n'+skill+'\n\n【合成模式知识库全文】\n'+kb
chunks=[full[i:i+9000] for i in range(0,len(full),9000)]
n=len(chunks)
print('chunks',n,'chars',len(full),flush=True)
for idx,c in enumerate(chunks,1):
    if idx<n:
        msg=f'下面分{n}条发给你我们合成模式的技能SKILL.md和知识库全文，这是第{idx}/{n}条。先不要分析，只回复收到第{idx}条，等我发完最后一条再统一回答。\n\n'+c
    else:
        msg=f'这是最后一条（第{idx}/{n}条），技能和知识库全文发完了。现在请你仔细多维度优化完善这套技能和知识库，并给出完整可执行解决方案，不许只讲原理。必须全问透、全覆盖：1)人物大小位置漂移怎么锁死；2)头发衣服手套保真（零修改原人像）；3)段头虚影和糊；4)背景灰底色差噪点；5)手脚变形；6)速度与步数（6步CFG1、LightX、16fps、244帧、720x1280生成1080交付）；7)24G显存28G内存不爆、每块内存释放；8)77帧分块衔接、continue_motion 5帧预热0-4帧够不够、交叉淡化几帧；9)验收标准（量什么数、阈值、看哪几帧）。输出要求：A先指出技能/知识库里错误、矛盾、过时、缺失之处，逐条列；B给出优化后的技能全文（可直接替换SKILL.md）；C给出知识库需要增删改的条目全文；D给出完整可执行流程：具体参数表、每步操作、命令/节点设置、最小验证（先两块）再整条、验收阈值、失败回退。数字必须具体，不要泛泛而谈。注意我们不擅自开跑，你只给方案。\n\n'+c
    p=os.path.join(HERE,f'gemini_chunk_{idx}.txt')
    open(p,'w',encoding='utf-8').write(msg)
    print('send',idx,'/',n,len(msg),flush=True)
    env=dict(os.environ,PYTHONUTF8='1')
    r=subprocess.run([sys.executable,os.path.join(HERE,'ask_gemini.py'),'--file',p,'--provider','gemini','--out',os.path.join(HERE,f'gemini_chunk_ans_{idx}.txt'),'--timeout','20'],env=env,capture_output=True,text=True,encoding='utf-8',errors='replace', creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    print((r.stdout or '')[-500:],flush=True)
    print('rc',r.returncode,flush=True)
    time.sleep(25)
print('ALL_SENT',flush=True)
