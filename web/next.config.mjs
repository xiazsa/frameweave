const nextConfig = {distDir:process.env.COMFYLAN_NEXT_DIST || ".next",experimental:{proxyClientMaxBodySize:"1025mb",proxyTimeout:600000},images:{remotePatterns:[{hostname:'*'}]},async rewrites(){return [{source:'/api/lan/:path*',destination:(process.env.COMFYLAN_BACKEND_URL || 'http://127.0.0.1:8091')+'/api/:path*'}]}};

export default nextConfig;


