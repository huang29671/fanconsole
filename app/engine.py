#!/usr/bin/python3
"""fanconsole on the installed RK3399. Boot files and system services are read-only."""
import collections
import fcntl
import secrets
import socketserver
import stat
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import signal
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
import control

VERSION = '2.3.0'
ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv('FANCONSOLE_DATA', '/usr/local/apps/@appdata/fanconsole'))
CONF, SNAP = DATA/'config.json', DATA/'run/state.json'
WWW = Path(os.getenv('FANCONSOLE_WWW', str(ROOT/'www')))
PREFIX = '/app/fanconsole'
SOCKET = ROOT/'app.sock'
CSRF = secrets.token_urlsafe(32)
CHIP = Path('/sys/class/pwm/pwmchip0')
PWM = CHIP/'pwm0'
PERIOD = 40000
MANIFEST = Path('/var/apps/fanconsole/manifest')
log = logging.getLogger('fanconsole')
exit_event = threading.Event()

def version():
    try:
        for line in MANIFEST.read_text().splitlines():
            if line.partition('=')[0].strip() == 'version':
                return line.partition('=')[-1].strip()
    except OSError:
        pass
    return VERSION

def atomic(path, value):
    tmp = None
    try:
        with tempfile.NamedTemporaryFile('w', dir=path.parent, delete=False, encoding='utf8') as f:
            tmp = f.name
            json.dump(value, f, ensure_ascii=False, allow_nan=False, indent=2 if path == CONF else None)
            if path == CONF:
                f.flush()
                os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if tmp:
            Path(tmp).unlink(missing_ok=True)

def read(path):
    return path.read_text(encoding='ascii').strip()

def temperatures():
    vals = {}
    for i in (0, 1):
        z = Path('/sys/class/thermal')/f'thermal_zone{i}'
        try:
            kind = read(z/'type')
            value = int(read(z/'temp'))
            if 0 < value <= 125000:
                vals[kind] = value/1000
        except (OSError, ValueError):
            pass
    return tuple(vals.get(k+'-thermal') for k in ('cpu','gpu'))

def correct_chip():
    return 'ff420010.pwm' in CHIP.resolve().parts

def good_channel():
    return (correct_chip() and read(PWM/'polarity') == 'inversed'
            and read(PWM/'period') == str(PERIOD) and read(PWM/'enable') == '1')

def apply(duty):
    if not correct_chip():
        raise OSError('PWM1 控制器未就绪或映射不符')
    if not PWM.is_dir():
        (CHIP/'export').write_text('0')
        for i in range(10):
            if (PWM/'enable').exists():
                break
            time.sleep(.04)
    if not good_channel():
        if read(PWM/'enable') == '1':
            (PWM/'enable').write_text('0')
        if int(read(PWM/'duty_cycle')) > PERIOD:
            (PWM/'duty_cycle').write_text('0')
        (PWM/'period').write_text(str(PERIOD))
        (PWM/'polarity').write_text('inversed')
        (PWM/'duty_cycle').write_text(str(PERIOD))
        (PWM/'enable').write_text('1')
        if not good_channel():
            raise OSError('PWM 极性或周期不符')
    goal = str(round(PERIOD*duty/100))
    node = PWM/'duty_cycle'
    if read(node) != goal:
        node.write_text(goal)
    if read(node) != goal or not good_channel():
        raise OSError('PWM 回读不符')
    return duty

class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.logic = control.Control()
        self.start = time.monotonic()
        self.last_snap = self.last_note = self.last_history = -1e9
        self.state = {}
        self.history = collections.deque(maxlen=151)
        self.warning = ''
        try:
            saved = json.loads(CONF.read_text(encoding='utf8')) if CONF.exists() else {}
            if not isinstance(saved,dict):
                raise ValueError
            # Do not silently resume an unattended stop after a restart.
            self.c = control.config(saved, {'mode':'auto'} if saved.get('mode') == 'off' else {})
        except (ValueError, TypeError, OSError):
            self.c = control.config({}, {})
            self.warning = '配置读取失败，已使用自动默认值。保存参数可重建配置。'
            log.warning(self.warning)
    def snapshot(self):
        with self.lock:
            state = dict(self.state)
            state['age'] = round(time.monotonic()-self.ticked,2)
            return dict(config=self.c, state=state, version=VERSION)
    def update(self, patch):
        with self.lock:
            if exit_event.is_set():
                raise ValueError('温控正在退出')
            next_c = control.config(self.c,patch)
            if self.c != next_c or self.warning:
                atomic(CONF, next_c)
                self.c, self.warning = next_c, ''
            self.tick()
            r = self.snapshot()
            r['ok'] = r['state']['pwm_ok']
            if not r['ok']:
                r['msg'] = r['state']['err']
            return r
    def tick(self):
        with self.lock:
            now = time.monotonic()
            try:
                st = self.logic.step(now, temperatures(), self.c)
            except Exception:
                log.exception('温控计算异常')
                st = dict(temp=None,cpu=None,gpu=None,ema=None,duty=100,target=100,
                          mode=self.c['mode'],reason='fault',err='温控计算异常',
                          protected=True,remaining=0)
            if st.pop('resume',False):
                self.c = control.config(self.c, {'mode':'auto'})
                try:
                    atomic(CONF,self.c)
                except OSError:
                    self.warning = '已恢复自动模式，设置未写入磁盘'
            try:
                st['duty'] = apply(st['duty'])
                st['pwm_ok'] = True
            except Exception as e:
                # Unknown is distinct from a confirmed 0% output. Retry next sample.
                if self.state.get('pwm_ok',True):
                    log.error('PWM 故障 %s',e)
                st.update(duty=None,pwm_ok=False,err='PWM 输出未确认，正在重试。请检查散热。')
                self.logic.output = 0
            for k in ('temp','gpu','cpu'):
                if st[k] is not None:
                    st[k] = round(st[k],1)
            st.update(ts=time.time(), uptime_s=int(now-self.start), load=list(os.getloadavg()),
                      running=None if st['duty'] is None else st['duty']>0,
                      curve=self.c['curve'], warning=self.warning)
            changed = any(self.state.get(k)!=st[k] for k in ('running','mode','err','pwm_ok'))
            self.state = st
            self.ticked = now
            if now-self.last_history >= 4 or changed:
                self.history.append((st['ts'],st['cpu'],st['gpu'],st['duty']))
                self.last_history = now
            if changed or now-self.last_snap >= 120:
                try:
                    atomic(SNAP,st)
                except OSError:
                    st['warning'] = '状态快照写入失败，实时控制仍在运行'
                self.last_snap = now
            if changed or now-self.last_note >= 900:
                log.info('cpu=%s gpu=%s pwm=%s mode=%s reason=%s %s',
                         st['cpu'], st['gpu'], st['duty'], st['mode'],st['reason'], st['err'])
                self.last_note = now

class Handler(BaseHTTPRequestHandler):
    server_version = 'FanConsole/'+VERSION
    types = {'index.html':'text/html; charset=utf-8','icon.svg':'image/svg+xml',
             'manifest.webmanifest':'application/manifest+json','icon-64.png':'image/png',
             'icon-256.png':'image/png','app.js':'text/javascript; charset=utf-8',
             'app.css':'text/css; charset=utf-8'}
    def log_message(self,*a):
        pass
    def send(self,obj,code=200,kind='application/json; charset=utf-8'):
        body = obj if isinstance(obj,bytes) else json.dumps(obj,ensure_ascii=False,allow_nan=False).encode()
        self.send_response(code)
        for k,v in [('Content-Type',kind),('Content-Length',str(len(body))),('Cache-Control','no-store'),
                    ('X-Content-Type-Options','nosniff'),('Referrer-Policy','no-referrer'),
                    ('Content-Security-Policy',"default-src 'self'; object-src 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'; form-action 'none'")]:
            self.send_header(k,v)
        self.end_headers()
        self.wfile.write(body)
    def route(self):
        path = self.path.partition('?')[0]
        if path == PREFIX:
            return '/'
        if path.startswith(PREFIX+'/'):
            path = path[len(PREFIX):]
        return path
    def admin(self):
        # Only the fnOS gateway (local privileged socket) supplies this context.
        flag = self.headers.get_all('X-Trim-Isadmin', [])
        ids = self.headers.get_all('X-Trim-Userid', [])
        return (len(flag)==1 and flag[0].strip().lower()=='true' and
                len(ids)==1 and ids[0].strip().isascii() and ids[0].strip().isdigit())
    def deny(self):
        if time.monotonic()-self.server.last_denial>60:
            log.warning('网关未提供管理员权限，用户标识存在=%s 管理字段存在=%s',
                        'X-Trim-Userid' in self.headers, 'X-Trim-Isadmin' in self.headers)
            self.server.last_denial = time.monotonic()
        return self.send({'ok':False, 'msg':'请在飞牛中使用管理员账号登录后重新打开风扇控制台'},403)
    def do_GET(self):
        if not self.admin():
            return self.deny()
        path = self.route()
        fn = path[1:] or 'index.html'
        if fn in self.types:
            try:
                body = (WWW/fn).read_bytes()
            except OSError:
                return self.send({'msg':'资源缺失'},404)
            return self.send(body,200,self.types[fn])
        if path == '/api/history':
            with engine.lock:
                h = list(engine.history)
            return self.send(h)
        if path not in ('/api/status','/api/config','/api/sysinfo'):
            return self.send({},404)
        resp = engine.snapshot()
        if path == '/api/status':
            resp['csrf'] = CSRF
        if path == '/api/config':
            return self.send(resp['config'])
        if path == '/api/sysinfo':
            st = resp['state']
            dt = Path('/boot/overlay-user/pwm1-fan.dtbo').is_file()
            try:
                enabled = any('pwm1-fan' in row.split('=',1)[1].replace(',',' ').split()
                              for row in Path('/boot/fnEnv.txt').read_text().splitlines()
                              if row.startswith('user_overlays='))
            except OSError:
                enabled = False
            resp.update(app=dict(name='fanconsole',version=version(),engine_version=VERSION,
                                 gateway=PREFIX,engine_pid=os.getpid()),
                        pwm=dict(ready=st['pwm_ok'] and st['age'] < 7, duty=st['duty'], period=PERIOD,
                                 channel=str(PWM), chip=str(CHIP)),
                        overlay=dict(boot_cfg_ok=dt and enabled,dtbo_exists=dt,fnenv_has_overlay=enabled,
                                     pwm_chip_present=correct_chip(),pwm_ready=st['pwm_ok'],
                                     need_reboot=dt and enabled and not correct_chip()))
        return self.send(resp)
    def do_POST(self):
        if not self.admin():
            return self.deny()
        path = self.route()
        if path not in ('/api/config','/api/duty','/api/mode'):
            return self.send({'ok':False,'msg':'不支持的操作'},404)
        try:
            if self.headers.get_content_type() != 'application/json':
                return self.send({'ok':False,'msg':'请求格式错误'},415)
            proof = self.headers.get('X-Fan-CSRF','')
            if not proof.isascii() or not secrets.compare_digest(proof,CSRF):
                return self.send({'ok':False,'msg':'页面已更新，请刷新后再试'},409)
            size = int(self.headers.get('Content-Length','0'))
            if not 0 < size <= 1024:
                raise ValueError('参数长度无效')
            patch = json.loads(self.rfile.read(size))
            if not isinstance(patch,dict) or not patch:
                raise ValueError('缺少参数')
            if path == '/api/duty':
                if set(patch) != {'duty'}:
                    raise ValueError('请指定手动输出')
                patch = dict(mode='manual',manual_duty=patch['duty'])
            elif path == '/api/mode' and set(patch) != {'mode'}:
                raise ValueError('请指定运行模式')
            elif path == '/api/config' and not set(patch) <= set(control.LIMITS):
                raise ValueError('此参数不可在线修改')
            resp = engine.update(patch)
            return self.send(resp,200 if resp['ok'] else 503)
        except (ValueError,TypeError,RecursionError) as e:
            return self.send({'ok':False,'msg':str(e)[:96]},400)
        except OSError:
            return self.send({'ok':False,'msg':'配置写入失败，请检查存储空间'},500)

class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    last_denial = -1e6
    def handle_error(self,request,client_address):
        log.warning('网关请求意外中断')

    def get_request(self):
        sock, addr = super().get_request()
        sock.settimeout(4)
        return sock,addr

def main():
    global engine
    os.umask(0o077)
    SNAP.parent.mkdir(exist_ok=True,parents=True)
    guard = (DATA/'engine.lock').open('a')
    fcntl.flock(guard,fcntl.LOCK_EX | fcntl.LOCK_NB)
    h = RotatingFileHandler(DATA/'engine.log',maxBytes=2*1024*1024,backupCount=3,encoding='utf8')
    h.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    log.setLevel(logging.INFO)
    log.addHandler(h)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig,lambda *_: exit_event.set())
    engine = Engine()
    try:
        engine.tick()
        if not engine.warning:
            try:
                if not CONF.exists() or json.loads(CONF.read_text(encoding='utf8')) != engine.c:
                    atomic(CONF,engine.c)
            except (OSError, ValueError):
                engine.warning = '温控配置未同步到磁盘'
        srv = None
        # Keep thermal management alive even if the web endpoint fails.
        def open_gateway():
            try:
                if SOCKET.exists() or SOCKET.is_symlink():
                    if not stat.S_ISSOCK(SOCKET.lstat().st_mode):
                        raise OSError('网关路径被占用')
                    SOCKET.unlink()
                listener = Server(str(SOCKET),Handler)
                SOCKET.chmod(0o600)
                threading.Thread(target=listener.serve_forever,daemon=True).start()
                return listener
            except OSError as ex:
                log.warning('网关启动失败 %s',ex)
        srv = open_gateway()
        retry = time.monotonic()+30
        log.info('风扇控制台 %s 已启动',VERSION)
        while not exit_event.wait(control.INTERVAL):
            engine.tick()
            if srv is None and time.monotonic()>=retry:
                srv=open_gateway()
                retry=time.monotonic()+30
    finally:
        with engine.lock:
            try:
                apply(100)
            except Exception:
                log.exception('退出时全速请求未确认')
            log.info('温控退出')
        if 'srv' in locals() and srv:
            srv.server_close()
            if SOCKET.is_socket():
                SOCKET.unlink()
if __name__=='__main__':
    main()
