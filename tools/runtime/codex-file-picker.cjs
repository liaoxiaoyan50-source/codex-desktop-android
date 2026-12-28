'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
let busy = false;
const canceled = () => ({canceled:true, filePaths:[]});

async function pick(op, owner, start='', env=process.env) {
  const dir=env.CODEX_PICKER_DIR;
  const roots=JSON.parse(env.CODEX_PICKER_ROOTS || '[]');
  if (!['refs','project'].includes(op) || !dir || !roots.length) throw Error('文件选择器尚未就绪');
  if (busy) return canceled();
  busy=true;
  const id=randomUUID(), temp=path.join(dir,id+'.tmp'), result=path.join(dir,id+'.json');
  try {
    await fs.writeFile(temp,JSON.stringify({v:1,id,op,start}),{flag:'wx',mode:0o600});
    await fs.rename(temp,path.join(dir,'request.json'));
    for (;;) {
      if (owner?.isDestroyed()) return canceled();
      let raw;
      try {
        const st=await fs.lstat(result);
        if (!st.isFile() || st.size>262144) throw Error('文件选择结果无效');
        raw=await fs.readFile(result,'utf8');
      } catch (err) {
        if (err.code!=='ENOENT') throw err;
        if (!await fs.stat(dir).then(()=>true,()=>false)) return canceled();
        await new Promise(resolve=>setTimeout(resolve,140)); continue;
      }
      const r=JSON.parse(raw);
      if (r.id!==id || r.v!==1) throw Error('文件选择会话已改变');
      if (r.error) throw Error(String(r.error));
      if (r.canceled===true) return canceled();
      if (r.canceled!==false || !Array.isArray(r.items) || !r.items.length || r.items.length>64 ||
          (op==='project' && r.items.length!==1)) throw Error('文件选择结果不完整');
      const filePaths=[];
      for (const {path:p,kind} of r.items) {
        if (typeof p!=='string' || !path.isAbsolute(p) || path.normalize(p)!==p ||
            !roots.some(root=>p===root || p.startsWith(root+'/'))) throw Error('选择的位置不可用');
        const st=await fs.lstat(p);
        if (!(kind==='folder' && st.isDirectory() || op==='refs' && kind==='file' && st.isFile()))
          throw Error('所选文件或文件夹已改变');
        filePaths.push(p);
      }
      return {canceled:false,filePaths};
    }
  } finally {
    busy=false;
    await Promise.all([temp,result].map(f=>fs.unlink(f).catch(()=>{})));
  }
}
module.exports = {pick};
