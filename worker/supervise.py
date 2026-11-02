"""Keep owned processes alive, rotate logs, and never terminate external ComfyUI."""
import json, logging, logging.handlers, os, socket, subprocess, sys, time, threading
from pathlib import Path
ROOT=Path(__file__).resolve().parent
cfg=json.loads((ROOT/'runtime.json').read_text(encoding='utf-8-sig'))
lock=(ROOT/'supervisor.lock').open('a+b')
if os.name=='nt':
    import msvcrt
    lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:sys.exit('Supervisor already running')
state=ROOT/'logs';state.mkdir(exist_ok=True)
handler=logging.handlers.RotatingFileHandler(state/'supervisor.log',maxBytes=5_000_000,backupCount=3,encoding='utf-8')
logging.basicConfig(level=logging.INFO,handlers=[handler]);log=logging.getLogger('supervisor')
children={};files={}
def port_open(port):
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=2):return True
    except OSError:return False
def start(name,command,cwd):
    flags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0
    children[name]=subprocess.Popen(command,cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,creationflags=flags)
    sink=logging.getLogger('child.'+name);sink.propagate=False
    if not sink.handlers:sink.addHandler(logging.handlers.RotatingFileHandler(state/(name+'.log'),maxBytes=10_000_000,backupCount=3,encoding='utf-8'))
    def drain(process):
        for line in iter(process.stdout.readline,b''):sink.info(line.decode('utf-8',errors='replace').rstrip())
    threading.Thread(target=drain,args=(children[name],),daemon=True).start()
    log.info('Started %s PID %s',name,children[name].pid)
while True:
    for spec in cfg['processes']:
        name=spec['name'];child=children.get(name)
        if child and child.poll() is None:continue
        if child:log.warning('%s exited with %s',name,child.returncode);children.pop(name)
        if spec.get('port') and port_open(spec['port']):continue
        try:start(name,spec['command'],spec['cwd'])
        except Exception:log.exception('Could not start %s',name)
    time.sleep(10)
