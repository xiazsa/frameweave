const nextConfig = {distDir:process.env.COMFYLAN_NEXT_DIST || ".next",experimental:{proxyClientMaxBodySize:"1025mb",proxyTimeout:600000},images:{remotePatterns:[{hostname:'*'}]},async rewrites(){return {beforeFiles:[{"source": "/", "destination": "/workspace.html", "missing": [{"type": "query", "key": "workspace"}, {"type": "header", "key": "sec-fetch-dest", "value": "iframe"}]}, {"source": "/studio", "destination": "/workspace.html", "missing": [{"type": "query", "key": "workspace"}, {"type": "header", "key": "sec-fetch-dest", "value": "iframe"}]}],afterFiles:[{source:'/api/lan/:path*',destination:(process.env.COMFYLAN_BACKEND_URL || 'http://127.0.0.1:8091')+'/api/:path*'}],fallback:[]}}};

export default nextConfig;


