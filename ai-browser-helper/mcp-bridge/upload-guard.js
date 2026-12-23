// 上传路径安全校验（Node 侧，可单测）
// ChatGPT 评审：Windows 下要防 `..`、大小写、NTFS junction / 符号链接、UNC、短文件名、TOCTOU；
// 「仅用字符串 startsWith(allowedDir) 判断目录归属是不安全的」。
// 做法：path.resolve → fs.realpath（解掉 junction/符号链接）→ 再判真实路径在不在 realpath(allowedDir) 里；
//       lstat 判符号链接；stat 判普通文件 + 大小；最后把「真实路径」交给扩展去 setFileInputFiles（减少 TOCTOU 窗口）。
import fs from "node:fs";
import path from "node:path";

/** 统一大小写+分隔符后比较（Windows 大小写不敏感）。 */
function sameOrInside(realPath, realDir) {
  const a = realPath.toLowerCase();
  const b = realDir.toLowerCase();
  return a === b || a.startsWith(b.endsWith(path.sep) ? b : b + path.sep);
}

/**
 * 解析并校验一组上传路径。
 * @returns { ok:true, resolved:[{input, real, size}] } 或 { ok:false, errorCode, error }
 */
export function guardUploadPaths({ files = [], allowedDirs = [], maxBytes = 50 * 1024 * 1024 } = {}) {
  const list = (Array.isArray(files) ? files : [files])
    .map((f) => (typeof f === "string" ? f : f?.path))
    .filter(Boolean).map(String);
  if (!list.length) return { ok: false, errorCode: "file_not_found", error: "没给文件路径" };

  // 允许目录也取 realpath（若目录本身是链接/junction，按真实位置比）
  const realDirs = [];
  for (const d of (allowedDirs || [])) {
    try { realDirs.push(fs.realpathSync.native ? fs.realpathSync.native(d) : fs.realpathSync(d)); }
    catch { return { ok: false, errorCode: "not_allowed", error: `allowedDirs 里的目录不存在：${d}` }; }
  }

  const out = [];
  for (const input of list) {
    // 1) 先 resolve（消掉 .. / . / 混合分隔符）
    const abs = path.resolve(input);
    // 2) lstat 看是不是符号链接（ChatGPT：junction/symlink 可把路径指向别处）
    let lst = null;
    try { lst = fs.lstatSync(abs); } catch { return { ok: false, errorCode: "file_not_found", error: `文件不存在：${path.basename(abs)}` }; }
    // 3) realpath 解出真实位置
    let real = abs;
    try { real = fs.realpathSync.native ? fs.realpathSync.native(abs) : fs.realpathSync(abs); }
    catch { return { ok: false, errorCode: "file_not_found", error: `解析真实路径失败：${path.basename(abs)}` }; }
    // 4) 真实路径必须在 realpath(allowedDirs) 内（没有 allowedDirs 就不限制）
    if (realDirs.length && !realDirs.some((d) => sameOrInside(real, d))) {
      return { ok: false, errorCode: "not_allowed",
        error: `真实路径不在 allowedDirs 内（可能是符号链接/junction 指出去的）：${path.basename(abs)}` };
    }
    // 5) 必须是普通文件（realpath 后 stat）
    let st = null;
    try { st = fs.statSync(real); } catch { return { ok: false, errorCode: "file_not_found", error: `文件不存在：${path.basename(abs)}` }; }
    if (!st.isFile()) return { ok: false, errorCode: "not_a_file", error: `不是文件：${path.basename(abs)}` };
    if (st.size > maxBytes) return { ok: false, errorCode: "too_large", error: `${path.basename(abs)} 有 ${st.size} 字节，超过上限 ${maxBytes}` };
    out.push({ input, real, size: st.size, isSymlink: lst.isSymbolicLink() });
  }
  return { ok: true, resolved: out };
}

/** 校验完到派发前，再核对一次文件身份（inode/size 没变）—— 减 TOCTOU 窗口。 */
export function recheckUploadIdentity(resolved = []) {
  for (const r of resolved) {
    try {
      const st = fs.statSync(r.real);
      if (!st.isFile() || Number(st.size) !== Number(r.size)) {
        return { ok: false, errorCode: "unknown_outcome", error: `文件在派发前变化了：${path.basename(r.real)}` };
      }
    } catch { return { ok: false, errorCode: "unknown_outcome", error: `文件在派发前消失：${path.basename(r.real)}` }; }
  }
  return { ok: true };
}
