"""FrameWeave API entrypoint. Local-only binding by default."""
import argparse
import os
from pathlib import Path

if __name__ == '__main__':
    parser=argparse.ArgumentParser(description='Run the FrameWeave API')
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--port',type=int,default=8091)
    args=parser.parse_args()
    root=Path(__file__).resolve().parent
    os.environ.setdefault('COMFYLAN_DATA',str(root/'data'))
    import uvicorn
    uvicorn.run('server.app:app',host=args.host,port=args.port,proxy_headers=False)
