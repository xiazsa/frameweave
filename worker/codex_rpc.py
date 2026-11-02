import asyncio,json,os,pathlib,time,shutil,subprocess
ROOT=pathlib.Path(__file__).resolve().parents[1]/'data/subscription-runtime'
ROOT.mkdir(parents=True,exist_ok=True)
class RPC:
 async def start(self,stderr_path=None):
  self.pending={};self.events=asyncio.Queue();self.serial=0
  env=os.environ.copy()
  for k in ['OPENAI_API_KEY','CODEX_API_KEY','CODEX_ACCESS_TOKEN']:env.pop(k,None)
  config=json.loads((ROOT.parent/'subscription-config.json').read_text(encoding='utf-8'))
  executable=config['codex_executable']
  if not pathlib.Path(executable).is_file():
   candidates=list((pathlib.Path(os.environ.get('LOCALAPPDATA',''))/'OpenAI'/'Codex'/'bin').glob('*/codex.exe'))
   fallback=shutil.which('codex.exe')
   if fallback and pathlib.Path(fallback).is_file():executable=fallback
   elif candidates:executable=str(max(candidates,key=lambda p:p.stat().st_mtime))
   else:raise FileNotFoundError('订阅执行程序不存在，请更新安装路径')
  if config.get('codex_home'):env['CODEX_HOME']=config['codex_home']
  args=[executable,'app-server','--listen','stdio://']
  for f in ['shell_tool','unified_exec','apps','plugins','multi_agent','browser_use','computer_use','shell_snapshot']:
   args+=['--disable',f]
  import tomllib
  user_config=pathlib.Path(env.get('CODEX_HOME',str(pathlib.Path.home()/'.codex')))/'config.toml'
  servers=tomllib.loads(user_config.read_text(encoding='utf-8')).get('mcp_servers',{}) if user_config.exists() else {}
  for name in servers:args+=['-c',f'mcp_servers.{name}.enabled=false']
  self.err=(pathlib.Path(stderr_path) if stderr_path else ROOT/'stderr.log').open('a',encoding='utf-8')
  # The subscription worker is a background service on Windows.  Without an
  # explicit CREATE_NO_WINDOW flag every app-server invocation can create a
  # visible console window, even though the parent worker itself is pythonw.
  creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
  self.p=await asyncio.create_subprocess_exec(*args,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=self.err,env=env,limit=64*1024*1024,creationflags=creationflags)
  self.reader=asyncio.create_task(self.read())
  await self.call('initialize',{'clientInfo':{'name':'comfylan_probe','version':'0.1.0'},'capabilities':{'experimentalApi':True}})
  await self.send({'method':'initialized'})
 async def send(self,d):
  self.p.stdin.write((json.dumps(d)+'\n').encode());await self.p.stdin.drain()
 async def read(self):
  while line:=await self.p.stdout.readline():
   try:d=json.loads(line)
   except:continue
   if 'id'in d and 'method'not in d:
    fut=self.pending.pop(d['id'],None)
    if fut and not fut.done():fut.set_result(d)
   elif 'id'in d:
    await self.send({'id':d['id'],'error':{'code':-32601,'message':'Interactive tools not supported by isolated image probe'}})
   else:await self.events.put(d)
 async def call(self,m,p):
  self.serial+=1;i=self.serial;f=asyncio.get_running_loop().create_future();self.pending[i]=f
  await self.send({'id':i,'method':m,'params':p});d=await asyncio.wait_for(f,45)
  if 'error'in d:raise RuntimeError(d['error'])
  return d['result']
 async def close(self):
  self.p.terminate();await self.p.wait();self.reader.cancel();self.err.close()

