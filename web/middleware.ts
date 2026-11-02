import { NextRequest, NextResponse } from 'next/server';

export default async function middleware(request: NextRequest) {
    const path = request.nextUrl.pathname;
    if (path === '/' || path.startsWith('/studio') || path.startsWith('/api/lan/')) return NextResponse.next();
    try {
        const r = await fetch((process.env.COMFYLAN_BACKEND_URL || 'http://127.0.0.1:8091') + '/api/me', { headers: { cookie: request.headers.get('cookie') || '' } });
        if (r.ok && (await r.json()).role === 'admin') return NextResponse.next();
    } catch { /* Fail closed if account service is unavailable. */ }
    return path.startsWith('/api/') ? NextResponse.json({ detail: '需要管理员权限' }, { status: 403 }) : NextResponse.redirect(new URL('/studio', request.url));
}

export const config = { matcher: ['/((?!_next/static|_next/image|favicon.ico).*)'] };
