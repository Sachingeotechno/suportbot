// All styles live inside the Shadow DOM, so host-site CSS cannot reach them (design §11).
export const css = (c: string, side: "right" | "left") => `
:host{all:initial}
[hidden]{display:none!important}
*{box-sizing:border-box;font-family:system-ui,-apple-system,"Segoe UI",Roboto,"Noto Sans","Noto Sans Devanagari",sans-serif}
.launcher{position:fixed;bottom:20px;${side}:20px;z-index:2147483000;display:flex;align-items:center;gap:8px;border:0;border-radius:999px;
  background:${c};color:#fff;padding:12px 18px;font-size:15px;font-weight:600;cursor:pointer;box-shadow:0 6px 24px rgba(0,0,0,.2)}
.launcher svg{width:22px;height:22px}
.panel{position:fixed;bottom:88px;${side}:20px;z-index:2147483001;width:380px;height:min(640px,calc(100vh - 110px));display:flex;flex-direction:column;
  background:#fff;border-radius:16px;overflow:hidden;box-shadow:0 12px 48px rgba(0,0,0,.25);color:#0f172a;font-size:14px;line-height:1.45}
.panel.page{position:static;width:100%;max-width:720px;height:100dvh;margin:0 auto;border-radius:0;box-shadow:none}
@media (max-width:480px){.panel:not(.page){inset:0;width:100%;height:100dvh;border-radius:0;bottom:0}}
.head{background:${c};color:#fff;padding:12px 14px;display:flex;align-items:center;gap:10px}
.head img{width:34px;height:34px;border-radius:50%;object-fit:cover;background:#fff}
.head .t{flex:1;min-width:0}.head .n{font-weight:700;font-size:15px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.head .s{font-size:12px;opacity:.85}
.lang{display:flex;border:1px solid rgba(255,255,255,.6);border-radius:8px;overflow:hidden}
.lang button{background:transparent;color:#fff;border:0;padding:4px 8px;font-size:12px;cursor:pointer}.lang button.on{background:#fff;color:${c};font-weight:700}
.x{background:transparent;border:0;color:#fff;font-size:22px;cursor:pointer;padding:0 4px;line-height:1}
.log{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px;background:#f8fafc}
.m{max-width:85%;padding:9px 12px;border-radius:14px;word-wrap:break-word;overflow-wrap:anywhere}
.m p{margin:0 0 6px}.m p:last-child{margin:0}.m ul,.m ol{margin:4px 0;padding-left:20px}.m a{color:${c}}
.m code{background:rgba(0,0,0,.06);padding:0 3px;border-radius:4px}
.bot{align-self:flex-start;background:#fff;border:1px solid #e2e8f0;border-bottom-left-radius:4px}
.me{align-self:flex-end;background:${c};color:#fff;border-bottom-right-radius:4px}.me a{color:#fff}
.cite{font-size:10px;background:#eef2ff;color:#4338ca;border-radius:4px;padding:0 3px;margin-left:1px}
.chips{display:flex;flex-wrap:wrap;gap:4px;margin-top:6px}.chip{font-size:11px;color:#475569;background:#f1f5f9;border-radius:6px;padding:1px 6px}
.btns{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}
.btns button,.qr button{border:1px solid ${c};color:${c};background:#fff;border-radius:999px;padding:6px 12px;font-size:13px;cursor:pointer}
.btns button.primary{background:${c};color:#fff}.btns button:disabled,.qr button:disabled{opacity:.5;cursor:default}
.qr{display:flex;flex-wrap:wrap;gap:6px}
.token{margin-top:8px;border:2px dashed #10b981;border-radius:12px;padding:10px 12px;background:#ecfdf5}
.token .l{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:#047857}.token .v{font:700 20px ui-monospace,Menlo,monospace;color:#064e3b;margin:2px 0}
.token .d{font-size:12px;color:#065f46}.token .a{display:flex;gap:6px;margin-top:8px}
.token .a button{border:1px solid #10b981;background:#fff;color:#047857;border-radius:8px;padding:4px 10px;font-size:12px;cursor:pointer}
.fb{display:flex;gap:4px;margin-top:4px}.fb button{border:0;background:transparent;cursor:pointer;font-size:14px;opacity:.45;padding:2px}.fb button.on{opacity:1}
.typing{align-self:flex-start;color:#64748b;font-size:12px;padding:4px 2px}
.typing i{display:inline-block;width:6px;height:6px;border-radius:50%;background:#94a3b8;margin-right:3px;animation:b 1s infinite}
.typing i:nth-child(2){animation-delay:.15s}.typing i:nth-child(3){animation-delay:.3s}
@keyframes b{0%,80%,100%{opacity:.3}40%{opacity:1}}
.err{align-self:center;background:#fef2f2;color:#b91c1c;font-size:12px;border-radius:8px;padding:6px 10px;text-align:center}
.sys{align-self:center;color:#64748b;font-size:12px;text-align:center;padding:2px 8px}
.m.op{border-left:3px solid #10b981}.m .who{font-size:11px;font-weight:600;color:#047857;margin-bottom:2px}
.disc{font-size:11px;color:#64748b;text-align:center;padding:0 12px 4px;background:#f8fafc}
form{display:flex;gap:8px;padding:10px;border-top:1px solid #e2e8f0;background:#fff;padding-bottom:max(10px,env(safe-area-inset-bottom))}
input{flex:1;min-width:0;border:1px solid #cbd5e1;border-radius:999px;padding:10px 14px;font-size:16px;outline:none}
input:focus{border-color:${c}}
form button{border:0;background:${c};color:#fff;border-radius:999px;padding:0 16px;font-size:14px;font-weight:600;cursor:pointer}
form button:disabled{opacity:.5}
form .mic{padding:0 12px;background:#fff;color:${c};border:1px solid ${c}}form .mic svg{width:18px;height:18px;vertical-align:middle}
.call{display:flex;align-items:center;gap:10px;padding:8px 12px;background:#ecfdf5;border-top:1px solid #a7f3d0;color:#065f46;font-size:13px}
.call .dot{width:10px;height:10px;border-radius:50%;background:#10b981;animation:b 1.2s infinite}.call .tm{font-variant-numeric:tabular-nums;color:#047857}
.call span.f{flex:1}.call button{border:0;background:#dc2626;color:#fff;border-radius:999px;padding:6px 14px;font-size:13px;font-weight:600;cursor:pointer}
`;
