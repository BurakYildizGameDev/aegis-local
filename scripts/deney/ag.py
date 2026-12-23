"""W13 deneyi: süreç bazlı yakalama (WinDivert) ile ortam değişkeni proxy'si neyi görüyor?"""
import http.server, json, os, pathlib, platform, shutil, subprocess, sys, tempfile, threading, time

tmp = pathlib.Path(tempfile.mkdtemp()); log = tmp / "akis.txt"; log.touch(); spec = tmp / "spec.txt"
addon = tmp / "ek.py"
addon.write_text('''
import asyncio, os, pathlib
from mitmproxy import ctx
class Ek:
    def running(self): asyncio.get_running_loop().create_task(self.izle())
    async def izle(self):
        son = None
        while True:
            p = pathlib.Path(os.environ["DENEY_SPEC"])
            if p.exists() and (m := p.read_text()) != son:
                son = m
                try: ctx.options.update(mode=[x for x in m.split("|") if x])
                except Exception as e: print("MOD HATASI", repr(e), flush=True)
            await asyncio.sleep(0.2)
    def request(self, f): open(os.environ["DENEY_LOG"], "a").write(f.request.pretty_url + "\\n")
    def error(self, f): open(os.environ["DENEY_LOG"], "a").write("HATA " + f.request.pretty_url + " " + str(f.error) + "\\n")
    def tls_failed_client(self, d): open(os.environ["DENEY_LOG"], "a").write("TLS-RED " + str(d.conn.sni) + "\\n")
addons = [Ek()]
''')
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self): self.send_response(200); self.send_header("Content-Length", "2"); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("0.0.0.0", 0), H); port = srv.server_port
threading.Thread(target=srv.serve_forever, daemon=True).start()
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.connect(("192.0.2.1", 9)); ip = s.getsockname()[0]
env = os.environ | {"DENEY_LOG": str(log), "DENEY_SPEC": str(spec), "PYTHONUTF8": "1"}
out = open(tmp / "mitm.log", "w", encoding="utf-8")
proxy = subprocess.Popen(["mitmdump", "--set", "flow_detail=0", "--mode", "regular@127.0.0.1:18080", "-s", str(addon)], env=env, stdout=out, stderr=out)
time.sleep(8)
hedef = tmp / "hedef.exe"; shutil.copy(r"C:\Windows\System32\curl.exe", hedef)
urls = {"loopback": f"http://127.0.0.1:{port}", "localhost": f"http://localhost:{port}", "kendi-ip": f"http://{ip}:{port}", "dis-http": "http://example.com", "dis-https": "https://example.com"}
def dotnet(u): return ["pwsh", "-NoProfile", "-Command", f"$c=[System.Net.Http.HttpClient]::new(); $c.Timeout=[TimeSpan]::FromSeconds(10); try{{ [int]$c.GetAsync('{u}').Result.StatusCode }}catch{{ $_.Exception.GetBaseException().Message }}"]
def curl(u): return [str(hedef), "-s", "-m", "10", "-o", "NUL", "-w", "%{http_code} %{errormsg}", u]
def cocuk(u): return ["cmd", "/c", str(hedef), "-s", "-m", "10", "-o", "NUL", "-w", "%{http_code}", u]
def dene(ad, istemci, ek=None):
    for k, u in urls.items():
        yol = f"{u}/{ad}-{k}"; t = time.time()
        r = subprocess.run(istemci(yol), capture_output=True, text=True, errors="replace", env=os.environ | (ek or {}), timeout=60)
        time.sleep(0.5); a = log.read_text()
        durum = "YAKALANDI" if yol in a else ("TLS-RED" if "TLS-RED example.com" in a else "görülmedi")
        log.write_text("" if "TLS-RED" in a else a)
        print(f"{platform.machine():6} {ad:16} {k:10} {durum:10} {time.time()-t:4.1f}s  {(r.stdout + r.stderr).strip()[:90]}", flush=True)
v = {"http_proxy": "http://127.0.0.1:18080", "https_proxy": "http://127.0.0.1:18080"}
def mod(m): spec.write_text("regular@127.0.0.1:18080|" + m); time.sleep(5)
try:
    dene("env-curl", curl, v); dene("env-dotnet", dotnet, v)
    mod("local:hedef.exe"); dene("ad-curl", curl); 
    mod("local:pwsh.exe"); dene("ad-dotnet", dotnet)
    mod("local:cmd.exe"); dene("ad-cocuk", cocuk)
finally:
    proxy.terminate(); out.close(); print("--- mitm\n" + (tmp / "mitm.log").read_text(encoding="utf-8", errors="replace")[-3000:])
