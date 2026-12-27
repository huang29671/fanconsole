"""Deterministic two-zone fan control. No file, clock or hardware access."""
import math

MODES = ('auto', 'manual', 'full', 'off')
LIMITS = {'start_temp': (40, 55), 'stop_temp': (32, 52),
          'min_duty': (22, 60), 'manual_duty': (22, 100)}
BASE = {'mode': 'auto', 'manual_duty': 50, 'start_temp': 49, 'stop_temp': 45, 'min_duty': 22}
RUN, REST, INTERVAL, HOT, PAUSE = 45, 25, 2, 70, 600
CURVE = [(52, 34), (56, 48), (60, 62), (64, 78), (68, 90), (HOT, 100)]

def config(old, patch):
    if not isinstance(patch, dict) or set(patch) - set(BASE):
        raise ValueError('参数名称无效')
    c = {**BASE, **{k: v for k, v in old.items() if k in BASE}, **patch}
    if c['mode'] not in MODES:
        raise ValueError('控制模式无效')
    for key, (lo, hi) in LIMITS.items():
        v = c[key]
        if type(v) not in (float, int) or not lo <= v <= hi or v != int(v):
            raise ValueError(f'请输入 {lo} 到 {hi} 之间的整数')
        c[key] = int(v)
    a, b, d = c['start_temp'], c['stop_temp'], c['min_duty']
    if a - b < 3:
        raise ValueError('停转温度至少比启动温度低 3°C')
    c.update(curve=[[a, d]] + [[x, max(y, d)] for x, y in CURVE if x > a],
             min_run_time=RUN, min_off_time=REST, interval=INTERVAL, max_duty=100,
             emergency_temp=HOT, pause_seconds=PAUSE,
             temp_paths=[f'/sys/class/thermal/thermal_zone{i}/temp' for i in (0, 1)])
    return c

def interpolate(c, temp):
    x, y = c['curve'][0]
    if temp <= x:
        return y
    for a, b in c['curve'][1:]:
        if temp <= a:
            return y + (b-y) * (temp-x)/(a-x)
        x, y = a, b
    return 100

class Control:
    def __init__(self):
        self.ema = self.last = self.prev = self.clear_at = None
        self.rate = self.output = self.pause_end = 0
        self.started = self.stopped = -1e6
        self.guarded = self.warm = False
        self.previous_mode = None

    def step(self, now, sensors, c):
        cpu, gpu = sensors
        a, b, floor = c['start_temp'], c['stop_temp'], c['min_duty']
        mode = c['mode']
        vals = [v for v in sensors if v is not None and math.isfinite(v) and 0 < v <= 125]
        t = max(vals) if vals else None
        dt = INTERVAL if self.last is None else max(0, now-self.last)
        if t is not None:
            if self.ema is None or dt > 12:
                self.ema, self.rate = t, 0
            elif dt >= .4:
                # Repeated requests must not change filter timing or inflate the slope.
                self.ema += (1 - .65 ** (dt/INTERVAL)) * (t-self.ema)
                self.rate += (1 - .5 ** (dt/INTERVAL)) * ((t-self.prev)/dt-self.rate)
            if self.last is None or dt >= .4:
                self.prev, self.last = t, now
        invalid = len(vals) != 2
        if invalid or t >= HOT:
            self.guarded, self.clear_at = True, None
        elif self.guarded:
            if t > 63:
                self.clear_at = None
            elif self.clear_at is None:
                self.clear_at = now + 10
            elif now >= self.clear_at:
                self.guarded = False
        if t is not None:
            self.warm = t >= 60 or (self.warm and t > 56)
        if mode == 'off' and self.previous_mode != 'off':
            self.pause_end = now + PAUSE
        self.previous_mode = mode
        resume = mode == 'off' and (now >= self.pause_end or self.warm or self.guarded)
        if resume:
            mode = self.previous_mode = 'auto'
        old = self.output
        error = ''
        if self.guarded:
            target = duty = 100
            reason = 'sensor' if invalid else 'hot' if t >= HOT else 'cooling'
            error = {'sensor':'温度传感器读数异常', 'hot':'达到高温保护阈值',
                     'cooling':'保护中，等待温度稳定'}[reason]
        elif mode == 'full':
            duty = target = 100
            reason = 'full'
        elif mode == 'off':
            duty = target = 0
            reason = 'off'
        elif mode == 'manual':
            duty = target = c['manual_duty']
            reason = 'manual'
        else:
            rapid = t >= a + 5
            rest = now-self.stopped < REST
            hold = now-self.started < RUN
            if not old and not rapid and (self.ema < a or rest):
                target = duty = 0
                reason = 'rest' if rest and self.ema >= a else 'idle'
            elif old and not hold and max(self.ema,t) <= b and self.rate <= .15:
                target = duty = 0
                reason = 'idle'
            else:
                base = max(self.ema,t) if rapid else self.ema
                boost = min(12, max(0,self.rate-.12)*16)
                target = min(100, round(interpolate(c,base)+boost))
                reason = 'hold' if hold and self.ema <= b else 'rising' if boost >= 2 else 'curve'
                if not old:
                    duty = max(34, target)
                    reason = 'spinup'
                elif now-self.started < 1.8:
                    duty = max(34, target)
                    reason = 'spinup'
                else:
                    step = min(1,dt/INTERVAL)
                    duty = max(floor, round(max(old-6*step, min(old+12*step, target))))
                    if abs(old-target) < 3 and old >= floor:
                        duty = old
        if self.warm and not self.guarded and mode != 'full':
            safe = round(interpolate(c,max(t,60)))
            if duty < safe or mode == 'manual' and duty <= safe:
                reason = 'warm'
                duty = target = safe
        if duty and not old:
            self.started = now
        if not duty and old:
            self.stopped = now
        self.output = duty
        return dict(cpu=cpu, gpu=gpu, temp=t, ema=round(self.ema,1) if self.ema is not None else None,
                    duty=duty, target=target, mode=mode, reason=reason, err=error,
                    resume=resume, protected=self.guarded or reason=='warm',
                    remaining=math.ceil(max(0, self.pause_end-now)) if mode=='off' else 0)
