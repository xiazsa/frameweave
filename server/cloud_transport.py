import os
import ipaddress
import re
import shlex
import subprocess
import sys
from pathlib import Path


def proxy_options(host):
    # OpenSSH substitutes %h into a shell command; validate before substitution.
    if not re.fullmatch(r'[A-Za-z0-9._:-]+',host):
        raise RuntimeError('云端 SSH 地址无效')
    mode=os.environ.get('COMFYLAN_SSH_MODE','direct')
    if mode=='direct':
        # HTTP API proxy requirements do not imply that SSH should use it.
        # Binding the physical LAN address prevents Windows TUN capture without
        # changing system routes or the user's global proxy configuration.
        address=os.environ.get('COMFYLAN_SSH_BIND_ADDRESS')
        if not address:return []
        parsed=ipaddress.ip_address(address)
        if parsed.is_unspecified or parsed.is_multicast or parsed.is_loopback:
            raise ValueError('Invalid SSH source address')
        return ['-o','BindAddress='+str(parsed)]
    if mode!='proxy':raise ValueError('Invalid SSH transport mode')
    proxy=os.environ.get('COMFYLAN_SSH_PROXY') or os.environ.get('COMFYLAN_OUTBOUND_PROXY')
    if not proxy:raise ValueError('Explicit SSH proxy mode requires a proxy')
    args=[sys.executable,str(Path(__file__).with_name('proxy_connect.py')),'--proxy',proxy,'%h','%p']
    command=subprocess.list2cmdline(args) if os.name=='nt' else shlex.join(args)
    return ['-o','ProxyCommand='+command]
