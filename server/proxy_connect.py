"""OpenSSH ProxyCommand bridge through the node's private HTTP CONNECT proxy."""
import argparse
import os
import re
import socket
import sys
import threading
from urllib.parse import urlsplit


def connect(proxy, host, port):
    if not re.fullmatch(r'[A-Za-z0-9._:-]+',host) or not 1 <= port <= 65535:
        raise ValueError('Invalid destination')
    parsed=urlsplit(proxy)
    if parsed.scheme!='http' or parsed.username or parsed.password or not parsed.hostname:
        raise ValueError('Expected a local HTTP proxy without embedded credentials')
    connection=socket.create_connection((parsed.hostname,parsed.port or 80),timeout=15)
    authority=('['+host+']' if ':' in host else host)+':'+str(port)
    try:
        connection.sendall(f'CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n'.encode('ascii'))
        header=b''
        while not header.endswith(b'\r\n\r\n'):
            byte=connection.recv(1)
            if not byte:raise ConnectionError('Proxy closed during handshake')
            header+=byte
            if len(header)>16384:raise ConnectionError('Proxy header too large')
        if header.split(b'\r\n',1)[0].split()[1]!=b'200':
            raise ConnectionError('Proxy refused CONNECT')
        connection.settimeout(None)
        return connection
    except BaseException:
        connection.close();raise


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--proxy',required=True);parser.add_argument('host');parser.add_argument('port',type=int)
    args=parser.parse_args()
    if os.name=='nt':
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(),os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(),os.O_BINARY)
    with connect(args.proxy,args.host,args.port) as connection:
        def upload():
            try:
                while data:=os.read(sys.stdin.fileno(),65536):connection.sendall(data)
                connection.shutdown(socket.SHUT_WR)
            except OSError:pass
        threading.Thread(target=upload,daemon=True).start()
        while data:=connection.recv(65536):
            while data:
                written=os.write(sys.stdout.fileno(),data)
                data=data[written:]

if __name__=='__main__':
    try:main()
    except Exception as error:
        print('SSH proxy connection failed: '+type(error).__name__,file=sys.stderr)
        sys.exit(1)
